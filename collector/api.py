#!/usr/bin/env python3
"""Common helpers for ScsbidInfoService collectors."""

from __future__ import annotations

import csv
import datetime as dt
import json
import time
from pathlib import Path
from typing import Dict, Iterable, List, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zipfile import ZipFile
import xml.etree.ElementTree as ET


BASE_URL = "http://apis.data.go.kr/1230000/as/ScsbidInfoService"
META_RESPONSE_FIELDS = {"resultCode", "resultMsg", "numOfRows", "pageNo", "totalCount"}


def load_env_file(path: Path) -> Dict[str, str]:
    env: Dict[str, str] = {}
    if not path.exists():
        return env
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip().strip("'").strip('"')
    return env


def resolve_service_key(env_map: Dict[str, str]) -> str:
    for key_name in ("DATA_GO_KR_API_KEY", "SERVICE_KEY", "API_KEY"):
        value = env_map.get(key_name, "").strip()
        if value:
            return value
    raise ValueError("Missing API key in .env. Set DATA_GO_KR_API_KEY (or SERVICE_KEY/API_KEY).")


def first_docx_path(docs_dir: Path) -> Path:
    matches = sorted(docs_dir.glob("*.docx"))
    if not matches:
        raise FileNotFoundError(f"Cannot find docx in {docs_dir}")
    return matches[0]


def iter_docx_blocks(docx_path: Path) -> Iterable[Tuple[str, List[List[str]] | str]]:
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    with ZipFile(docx_path) as zipped:
        xml_bytes = zipped.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    body = root.find("w:body", ns)
    if body is None:
        return

    for child in list(body):
        local_tag = child.tag.rsplit("}", 1)[-1]
        if local_tag == "p":
            text = "".join(t.text or "" for t in child.findall(".//w:t", ns)).strip()
            if text:
                yield ("p", text)
        elif local_tag == "tbl":
            rows: List[List[str]] = []
            for tr in child.findall("./w:tr", ns):
                row: List[str] = []
                for tc in tr.findall("./w:tc", ns):
                    cell_text = "".join(t.text or "" for t in tc.findall(".//w:t", ns)).strip()
                    row.append(cell_text)
                if any(row):
                    rows.append(row)
            yield ("tbl", rows)


def extract_response_field_map(docx_path: Path, operation_title: str) -> Dict[str, str]:
    in_target_section = False
    expect_response_table = False
    title_anchor = f"[{operation_title}] 오퍼레이션 명세"

    for block_type, payload in iter_docx_blocks(docx_path):
        if block_type == "p":
            text = str(payload)
            if title_anchor in text:
                in_target_section = True
                expect_response_table = False
                continue

            if (
                in_target_section
                and text.startswith("[")
                and "오퍼레이션 명세" in text
                and title_anchor not in text
            ):
                break

            if in_target_section and text == "응답 메시지 명세":
                expect_response_table = True
                continue

        if block_type == "tbl" and in_target_section and expect_response_table:
            rows = payload  # type: ignore[assignment]
            field_map: Dict[str, str] = {}
            for row in rows[1:]:
                if len(row) < 2:
                    continue
                eng = row[0].strip()
                kor = row[1].strip()
                if not eng or eng == "항목명(영문)":
                    continue
                field_map[eng] = kor or eng
            if not field_map:
                raise ValueError(f"{operation_title}: empty response mapping")
            return field_map

    raise ValueError(f"{operation_title}: response mapping not found in document")


def parse_date(value: str) -> dt.date:
    try:
        return dt.datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"Invalid date: {value} (expected YYYY-MM-DD)") from exc


def month_ranges(start_date: dt.date, end_date: dt.date) -> List[Tuple[str, str]]:
    ranges: List[Tuple[str, str]] = []
    cursor = dt.date(start_date.year, start_date.month, 1)
    while cursor <= end_date:
        next_month = (cursor.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        month_end = next_month - dt.timedelta(days=1)
        chunk_start = max(start_date, cursor)
        chunk_end = min(end_date, month_end)
        if chunk_start <= chunk_end:
            ranges.append((chunk_start.strftime("%Y%m%d") + "0000", chunk_end.strftime("%Y%m%d") + "2359"))
        cursor = next_month
    return ranges


def fetch_json(url: str, params: Dict[str, str], timeout: int, retries: int) -> Dict:
    query = urlencode(params, doseq=True)
    full_url = f"{url}?{query}"
    headers = {"User-Agent": "scsbid-info-collector/1.0"}

    for attempt in range(1, retries + 1):
        try:
            request = Request(full_url, headers=headers, method="GET")
            with urlopen(request, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            if attempt >= retries:
                raise RuntimeError(f"API request failed ({full_url}) - {exc}") from exc
            time.sleep(min(2.0 * attempt, 8.0))
    raise RuntimeError("Unexpected API failure")


def normalize_items(body_obj: Dict) -> List[Dict[str, object]]:
    items_obj = body_obj.get("items", {})
    if isinstance(items_obj, list):
        return [x for x in items_obj if isinstance(x, dict)]
    if not isinstance(items_obj, dict):
        return []
    item_obj = items_obj.get("item")
    if isinstance(item_obj, list):
        return [x for x in item_obj if isinstance(x, dict)]
    if isinstance(item_obj, dict):
        return [item_obj]
    return []


def as_int(value: object, default: int = 0) -> int:
    if value is None:
        return default
    text = str(value).replace(",", "").strip()
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        return default


def fetch_operation_paginated(
    operation_name: str,
    params_base: Dict[str, str],
    num_of_rows: int,
    timeout: int,
    retries: int,
    pause_sec: float,
) -> List[Dict[str, object]]:
    endpoint = f"{BASE_URL}/{operation_name}"
    all_rows: List[Dict[str, object]] = []
    page = 1
    while True:
        params = dict(params_base)
        params["pageNo"] = str(page)
        params["numOfRows"] = str(num_of_rows)
        payload = fetch_json(endpoint, params, timeout=timeout, retries=retries)
        response_obj = payload.get("response", {})
        if not isinstance(response_obj, dict):
            raise RuntimeError(f"{operation_name}: invalid response (missing response)")
        header_obj = response_obj.get("header", {})
        body_obj = response_obj.get("body", {})
        if not isinstance(header_obj, dict) or not isinstance(body_obj, dict):
            raise RuntimeError(f"{operation_name}: invalid response (missing header/body)")

        result_code = str(header_obj.get("resultCode", ""))
        result_msg = str(header_obj.get("resultMsg", ""))
        if result_code != "00":
            raise RuntimeError(f"{operation_name}: resultCode={result_code}, resultMsg={result_msg}")

        total_count = as_int(body_obj.get("totalCount"), default=0)
        rows = normalize_items(body_obj)
        all_rows.extend(rows)

        if total_count <= 0:
            break
        if page * num_of_rows >= total_count:
            break
        if not rows:
            break
        page += 1
        if pause_sec > 0:
            time.sleep(pause_sec)
    return all_rows


def fetch_operation_by_date(
    operation_name: str,
    service_key: str,
    inqry_div: str,
    inqry_bgn_dt: str,
    inqry_end_dt: str,
    num_of_rows: int,
    timeout: int,
    retries: int,
    pause_sec: float,
) -> List[Dict[str, object]]:
    params = {
        "ServiceKey": service_key,
        "type": "json",
        "inqryDiv": inqry_div,
        "inqryBgnDt": inqry_bgn_dt,
        "inqryEndDt": inqry_end_dt,
    }
    return fetch_operation_paginated(
        operation_name=operation_name,
        params_base=params,
        num_of_rows=num_of_rows,
        timeout=timeout,
        retries=retries,
        pause_sec=pause_sec,
    )


def fetch_operation_by_bid_notice(
    operation_name: str,
    service_key: str,
    bid_ntce_no: str,
    num_of_rows: int,
    timeout: int,
    retries: int,
    pause_sec: float,
    inqry_div: str | None = None,
    bid_ntce_ord: str | None = None,
    bid_clsfc_no: str | None = None,
    rbid_no: str | None = None,
) -> List[Dict[str, object]]:
    params = {
        "ServiceKey": service_key,
        "type": "json",
        "bidNtceNo": bid_ntce_no,
    }
    if inqry_div:
        params["inqryDiv"] = inqry_div
    if bid_ntce_ord:
        params["bidNtceOrd"] = bid_ntce_ord
    if bid_clsfc_no:
        params["bidClsfcNo"] = bid_clsfc_no
    if rbid_no:
        params["rbidNo"] = rbid_no

    return fetch_operation_paginated(
        operation_name=operation_name,
        params_base=params,
        num_of_rows=num_of_rows,
        timeout=timeout,
        retries=retries,
        pause_sec=pause_sec,
    )


def serialize_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def make_unique_headers(ordered_fields: List[str], field_map: Dict[str, str]) -> Dict[str, str]:
    used: Dict[str, int] = {}
    headers: Dict[str, str] = {}
    for field in ordered_fields:
        base = field_map.get(field, field).strip() or field
        if base not in used:
            used[base] = 1
            headers[field] = base
            continue
        used[base] += 1
        headers[field] = f"{base}({field})"
    return headers


def build_ordered_fields(records: List[Dict[str, object]], field_map: Dict[str, str]) -> List[str]:
    discovered_fields: List[str] = []
    discovered_set = set()
    for row in records:
        for key in row.keys():
            if key not in discovered_set:
                discovered_set.add(key)
                discovered_fields.append(key)

    documented_item_fields = [f for f in field_map.keys() if f not in META_RESPONSE_FIELDS]
    ordered_fields = [f for f in documented_item_fields if f in discovered_set or not records]
    ordered_fields.extend([f for f in discovered_fields if f not in ordered_fields])
    return ordered_fields


def write_csv(csv_path: Path, records: List[Dict[str, object]], field_map: Dict[str, str]) -> None:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    ordered_fields = build_ordered_fields(records, field_map)
    headers = make_unique_headers(ordered_fields, field_map)
    output_headers = [headers[f] for f in ordered_fields]

    with csv_path.open("w", encoding="utf-8-sig", newline="") as fp:
        writer = csv.DictWriter(fp, fieldnames=output_headers)
        writer.writeheader()
        for row in records:
            out = {headers[f]: serialize_value(row.get(f, "")) for f in ordered_fields}
            writer.writerow(out)


def koreanize_records(records: List[Dict[str, object]], field_map: Dict[str, str]) -> List[Dict[str, str]]:
    ordered_fields = build_ordered_fields(records, field_map)
    headers = make_unique_headers(ordered_fields, field_map)
    result: List[Dict[str, str]] = []
    for row in records:
        converted = {headers[f]: serialize_value(row.get(f, "")) for f in ordered_fields}
        result.append(converted)
    return result
