#!/usr/bin/env python3
"""Database schema definitions and field mappings for bid analysis."""

from __future__ import annotations

# ─── API JSON field → DB column mappings ─────────────────────────

# 낙찰목록 (getScsbidListSttusCnstwk)
BID_RESULTS_API_MAP = {
    "bidNtceNo": "bid_ntce_no",
    "bidNtceOrd": "bid_ntce_ord",
    "bidClsfcNo": "bid_clsfc_no",
    "rbidNo": "rbid_no",
    "ntceDivCd": "ntce_div_cd",
    "bidNtceNm": "bid_ntce_nm",
    "prtcptCnum": "prtcpt_cnum",
    "bidwinnrNm": "fnl_scsbid_nm",
    "bidwinnrBizno": "fnl_scsbid_bizno",
    "bidwinnrCeoNm": "fnl_scsbid_rprs",
    "bidwinnrAdrs": "fnl_scsbid_addr",
    "bidwinnrTelNo": "fnl_scsbid_tel",
    "sucsfbidAmt": "fnl_scsbid_amt",
    "sucsfbidRate": "fnl_scsbid_rate",
    "rlOpengDt": "rl_openg_dt",
    "dminsttCd": "dmnd_instt_cd",
    "dminsttNm": "dmnd_instt_nm",
    "rgstDt": "reg_dt",
    "fnlSucsfDate": "fnl_scsbid_dt",
    "fnlSucsfCorpOfcl": "fnl_scsbid_chrgr",
}

# 개찰결과 공사 목록 (getOpengResultListInfoCnstwk)
NOTICES_API_MAP = {
    "bidNtceNo": "bid_ntce_no",
    "bidNtceOrd": "bid_ntce_ord",
    "bidClsfcNo": "bid_clsfc_no",
    "rbidNo": "rbid_no",
    "bidNtceNm": "bid_ntce_nm",
    "opengDt": "openg_dt",
    "prtcptCnum": "prtcpt_cnum",
    "opengCorpInfo": "openg_corp_info",
    "progrsDivCdNm": "progs_div_cd_nm",
    "inptDt": "input_dt",
    "rsrvtnPrceFileExistnceYn": "prepar_pc_yn",
    "ntceInsttCd": "ntce_instt_cd",
    "ntceInsttNm": "ntce_instt_nm",
    "dminsttCd": "dmnd_instt_cd",
    "dminsttNm": "dmnd_instt_nm",
    "opengRsltNtcCntnts": "openg_rslt_cn",
}

# 개찰완료 목록 (getOpengResultListInfoOpengCompt)
OPENG_COMPT_API_MAP = {
    "opengRsltDivNm": "openg_rslt_nm",
    "bidNtceNo": "bid_ntce_no",
    "bidNtceOrd": "bid_ntce_ord",
    "bidClsfcNo": "bid_clsfc_no",
    "rbidNo": "rbid_no",
    "opengRank": "openg_rank",
    "prcbdrBizno": "bidder_bizno",
    "prcbdrNm": "bidder_nm",
    "prcbdrCeoNm": "bidder_rprs_nm",
    "bidprcAmt": "bid_amt",
    "bidprcrt": "bid_rate",
    "rmrk": "rmrk",
    "cnsttyAccotBidAmtUrl": "bid_amt_url",
    "drwtNo1": "lottery_no1",
    "drwtNo2": "lottery_no2",
    "bidprcDt": "bid_dt",
}

# ─── Korean CSV header → DB column mappings (for migration) ─────

BID_RESULTS_KOR_MAP = {
    "입찰공고번호": "bid_ntce_no",
    "입찰공고차수": "bid_ntce_ord",
    "입찰분류번호": "bid_clsfc_no",
    "재입찰번호": "rbid_no",
    "공고구분코드": "ntce_div_cd",
    "입찰공고명": "bid_ntce_nm",
    "참가업체수": "prtcpt_cnum",
    "최종낙찰업체명": "fnl_scsbid_nm",
    "최종낙찰업체사업자등록번호": "fnl_scsbid_bizno",
    "최종낙찰업체대표자명": "fnl_scsbid_rprs",
    "최종낙찰업체주소": "fnl_scsbid_addr",
    "최종낙찰업체전화번호": "fnl_scsbid_tel",
    "최종낙찰금액": "fnl_scsbid_amt",
    "최종낙찰률": "fnl_scsbid_rate",
    "실개찰일시": "rl_openg_dt",
    "수요기관코드": "dmnd_instt_cd",
    "수요기관명": "dmnd_instt_nm",
    "등록일시": "reg_dt",
    "최종낙찰일자": "fnl_scsbid_dt",
    "최종낙찰업체담당자": "fnl_scsbid_chrgr",
}

NOTICES_KOR_MAP = {
    "입찰공고번호": "bid_ntce_no",
    "입찰공고차수": "bid_ntce_ord",
    "입찰분류번호": "bid_clsfc_no",
    "재입찰번호": "rbid_no",
    "입찰공고명": "bid_ntce_nm",
    "개찰일시": "openg_dt",
    "참가업체수": "prtcpt_cnum",
    "개찰업체정보": "openg_corp_info",
    "진행구분코드명": "progs_div_cd_nm",
    "입력일시": "input_dt",
    "예비가격파일존재여부": "prepar_pc_yn",
    "공고기관코드": "ntce_instt_cd",
    "공고기관명": "ntce_instt_nm",
    "수요기관코드": "dmnd_instt_cd",
    "수요기관명": "dmnd_instt_nm",
    "개찰결과공지내용": "openg_rslt_cn",
}

OPENG_COMPT_KOR_MAP = {
    "개찰결과구분명": "openg_rslt_nm",
    "입찰공고번호": "bid_ntce_no",
    "입찰공고차수": "bid_ntce_ord",
    "입찰분류번호": "bid_clsfc_no",
    "재입찰번호": "rbid_no",
    "개찰순위": "openg_rank",
    "투찰업체사업자등록번호": "bidder_bizno",
    "투찰업체명": "bidder_nm",
    "투찰업체대표자명": "bidder_rprs_nm",
    "투찰금액": "bid_amt",
    "투찰률": "bid_rate",
    "비고": "rmrk",
    "공종별입찰금액URL": "bid_amt_url",
    "추첨번호1": "lottery_no1",
    "추첨번호2": "lottery_no2",
    "투찰일시": "bid_dt",
}

# ─── DDL ─────────────────────────────────────────────────────────

SCHEMA_DDL = """
-- Core data tables
CREATE TABLE IF NOT EXISTS notices (
    bid_ntce_no     TEXT NOT NULL,
    bid_ntce_ord    TEXT NOT NULL,
    bid_clsfc_no    TEXT NOT NULL,
    rbid_no         TEXT NOT NULL,
    bid_ntce_nm     TEXT,
    openg_dt        TEXT,
    prtcpt_cnum     INTEGER,
    openg_corp_info TEXT,
    progs_div_cd_nm TEXT,
    input_dt        TEXT,
    prepar_pc_yn    TEXT,
    ntce_instt_cd   TEXT,
    ntce_instt_nm   TEXT,
    dmnd_instt_cd   TEXT,
    dmnd_instt_nm   TEXT,
    openg_rslt_cn   TEXT,
    PRIMARY KEY (bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no)
);

CREATE TABLE IF NOT EXISTS bid_results (
    bid_ntce_no     TEXT NOT NULL,
    bid_ntce_ord    TEXT NOT NULL,
    bid_clsfc_no    TEXT NOT NULL,
    rbid_no         TEXT NOT NULL,
    ntce_div_cd     TEXT,
    bid_ntce_nm     TEXT,
    prtcpt_cnum     INTEGER,
    fnl_scsbid_nm   TEXT,
    fnl_scsbid_bizno TEXT,
    fnl_scsbid_rprs TEXT,
    fnl_scsbid_addr TEXT,
    fnl_scsbid_tel  TEXT,
    fnl_scsbid_amt  REAL,
    fnl_scsbid_rate REAL,
    rl_openg_dt     TEXT,
    dmnd_instt_cd   TEXT,
    dmnd_instt_nm   TEXT,
    reg_dt          TEXT,
    fnl_scsbid_dt   TEXT,
    fnl_scsbid_chrgr TEXT,
    PRIMARY KEY (bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no)
);

CREATE TABLE IF NOT EXISTS bidders (
    bizno           TEXT NOT NULL PRIMARY KEY,
    name            TEXT,
    rprs_nm         TEXT
);

CREATE TABLE IF NOT EXISTS openg_compt (
    bid_ntce_no     TEXT NOT NULL,
    bid_ntce_ord    TEXT NOT NULL,
    bid_clsfc_no    TEXT NOT NULL,
    rbid_no         TEXT NOT NULL,
    openg_rank      INTEGER,
    bidder_bizno    TEXT NOT NULL,
    bid_amt         REAL,
    bid_rate        REAL,
    rmrk            TEXT,
    bid_amt_url     TEXT,
    bid_dt          TEXT,
    lottery_no1     TEXT,
    lottery_no2     TEXT,
    openg_rslt_nm   TEXT,
    PRIMARY KEY (bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no, bidder_bizno)
);

-- Collection management tables
CREATE TABLE IF NOT EXISTS date_range_collection (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    api_name        TEXT NOT NULL,
    period_start    TEXT NOT NULL,
    period_end      TEXT NOT NULL,
    status          TEXT NOT NULL,
    records_count   INTEGER DEFAULT 0,
    collected_at    TEXT NOT NULL,
    error_msg       TEXT,
    UNIQUE(api_name, period_start, period_end)
);

CREATE TABLE IF NOT EXISTS notice_collection_queue (
    bid_ntce_no     TEXT NOT NULL,
    bid_ntce_ord    TEXT NOT NULL,
    bid_clsfc_no    TEXT NOT NULL,
    rbid_no         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    priority        INTEGER NOT NULL DEFAULT 3,
    prtcpt_cnum     INTEGER,
    records_count   INTEGER DEFAULT 0,
    collected_at    TEXT,
    error_msg       TEXT,
    retry_count     INTEGER DEFAULT 0,
    PRIMARY KEY (bid_ntce_no, bid_ntce_ord, bid_clsfc_no, rbid_no)
);

CREATE TABLE IF NOT EXISTS daily_api_calls (
    call_date       TEXT NOT NULL PRIMARY KEY,
    call_count      INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS collection_sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at      TEXT NOT NULL,
    ended_at        TEXT,
    phase           TEXT NOT NULL,
    target_desc     TEXT,
    api_calls_used  INTEGER DEFAULT 0,
    records_added   INTEGER DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'running',
    resume_info     TEXT
);

-- Indexes for analysis performance
CREATE INDEX IF NOT EXISTS idx_notices_progs ON notices(progs_div_cd_nm);
CREATE INDEX IF NOT EXISTS idx_notices_openg_dt ON notices(openg_dt);
CREATE INDEX IF NOT EXISTS idx_bid_results_bizno ON bid_results(fnl_scsbid_bizno);
CREATE INDEX IF NOT EXISTS idx_bid_results_dt ON bid_results(fnl_scsbid_dt);
CREATE INDEX IF NOT EXISTS idx_openg_compt_bidder ON openg_compt(bidder_bizno);
CREATE INDEX IF NOT EXISTS idx_openg_compt_rate ON openg_compt(bid_rate);
CREATE INDEX IF NOT EXISTS idx_openg_compt_notice ON openg_compt(bid_ntce_no);
CREATE INDEX IF NOT EXISTS idx_openg_compt_rmrk ON openg_compt(rmrk);
CREATE INDEX IF NOT EXISTS idx_queue_status_pri ON notice_collection_queue(status, priority);
"""
