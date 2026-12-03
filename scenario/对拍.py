#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
磨顶甲到阈写 —— 独立对拍器（不 import 驱动、不相信驱动内存，只对活页 HTTP + 落盘快照 + 纸面文件）。

用法：
  /workspace/.venv/bin/python /workspace/scenario/对拍.py --tag 同刷
  （重启服务后）
  /workspace/.venv/bin/python /workspace/scenario/对拍.py --tag 拉起后

规则（题面）：
  * 磨损页缺列（尤其缺原列 wear）时，到阈对拍先红（闸门失败，退出码 2）；
  * 唯一听法=听先迁：磨顶甲到阈决定写必须号变到空闲备块、旧块残留且次数停在阈、
    代次+1对齐、备块空闲减一、迁迹有“磨损先迁”；
  * 未阈6甲(lba6) 不得迁；磨顶半6(lba7) 半截错位样单独归档；副卡磨损行全 0；
    种子逻辑号2(lba2→物12) 不被带走；块规阈值保持 5（不得改阈值冒充入口）；
  * 核读刷新投影物理号跟映射一致；重启拉起后活页与库内映射/磨损一致。

产物：/workspace/纸面/磨顶甲到阈写/对拍结果-<tag>.{md,json}
退出码：0 全绿；1 有红项；2 闸门先红或连不上服务。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import urllib.error
import urllib.request
from urllib.parse import quote
from datetime import datetime, timezone
from pathlib import Path

BASE = "http://127.0.0.1:12700/api"
DIR = Path("/workspace/纸面/磨顶甲到阈写")
SNAP = DIR / "snapshots"
DB = Path("/workspace/data/sparemap.db")
THRESHOLD = 5

results: list[dict] = []


def check(cid: str, desc: str, ok: bool, detail: str = "") -> bool:
    results.append({"id": cid, "核对": desc, "通过": bool(ok), "明细": detail})
    print(f"[{'绿' if ok else '红'}] {cid} {desc} :: {detail}")
    return bool(ok)


class GateRed(Exception):
    pass


def wear_gate(rows: list[dict]) -> None:
    """磨损页缺列闸门：缺 wear 原列或关键字段 -> 到阈对拍先红。"""
    if not rows or not isinstance(rows[0], dict):
        raise GateRed("磨损页为空或结构异常，到阈对拍先红")
    cols = set(rows[0].keys())
    if "wear" not in cols:
        raise GateRed(f"磨损页缺原列 wear（现有列 {sorted(cols)}），到阈对拍先红")
    missing = {"phys_no", "wear_limit"} - cols
    if missing:
        raise GateRed(f"磨损页缺列 {sorted(missing)}（现有列 {sorted(cols)}），到阈对拍先红")


def api(path: str, method: str = "GET", body: dict | None = None):
    url = BASE + quote(path, safe="/")
    data = None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8")
            return json.loads(text) if text else None
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail}") from None


def wrow(wear: list[dict], phys: int) -> dict:
    return next(r for r in wear if r["phys_no"] == phys)


def mrow(maps: list[dict], lba: int) -> dict:
    return next(r for r in maps if r["lba"] == lba)


def load_snap(name: str):
    p = SNAP / f"{name}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def main() -> int:
    global BASE, DIR, SNAP, DB
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=BASE)
    ap.add_argument("--tag", default="对拍")
    ap.add_argument("--dir", default=str(DIR))
    ap.add_argument("--db", default=str(DB))
    args = ap.parse_args()
    BASE = args.base.rstrip("/")
    DIR = Path(args.dir)
    SNAP = DIR / "snapshots"
    DB = Path(args.db)

    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"=== 磨顶甲到阈写 · 独立对拍（tag={args.tag}）{started} ===")

    # 0. 闸门自检：合成一份缺 wear 列的磨损页，必须判红
    try:
        wear_gate([{"phys_no": 0, "kind": "在用", "soft_hits": 0}])
        check("GATE-SELF", "缺列闸门对‘缺wear列’样例必须先红", False, "闸门未拦截缺列样例")
    except GateRed as e:
        check("GATE-SELF", "缺列闸门对‘缺wear列’样例先红（闸门有效）", True, str(e))

    # 1. 连服务 + 活页闸门（真页缺列则直接先红退出 2）
    try:
        health = api("/健康")
        check("CONN", "API 可连且健康", health and health.get("状态") == "正常", json.dumps(health, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001
        print(f"[先红] 连不上 API：{e}", file=sys.stderr)
        write_report(args.tag, started, fatal=f"连不上 API：{e}")
        return 2
    try:
        wear = api("/磨损")
        wear_gate(wear)
        check("GATE-LIVE", "活磨损页原列齐备（phys_no/wear/wear_limit），允许到阈对拍", True,
              "列=" + json.dumps(sorted(wear[0].keys()), ensure_ascii=False))
    except GateRed as e:
        print(f"[先红] {e}", file=sys.stderr)
        write_report(args.tag, started, fatal=str(e))
        return 2

    rules = api("/块规")
    maps = api("/映射")
    face = api("/盘面")
    spare = api("/备块")
    trail = api("/迁迹")
    erase = api("/擦除")
    inflight = api("/在途")
    media = api("/介质")

    # 2. 块规阈值未被冒充入口改动
    check("RULE-1", "块规磨损阈值仍为 5（未改阈值冒充本题写入入口）",
          rules["wear_limit"] == THRESHOLD, f"wear_limit={rules['wear_limit']}")
    check("RULE-2", "磨损页每行 wear_limit 旁读均为 5",
          all(r.get("wear_limit") == THRESHOLD for r in wear),
          "wear_limit 集合=" + json.dumps(sorted({r.get('wear_limit') for r in wear}), ensure_ascii=False))

    # 3. 磨顶甲终态（连续两笔听先迁后的账）：lba0 → 物14 / 第3代 / 对齐
    m0 = mrow(maps, 0)
    w14 = wrow(wear, 14)
    w0 = wrow(wear, 0)
    w13 = wrow(wear, 13)
    check("MAIN-FINAL-MAP", "磨顶甲终态映射 lba0→物14、第3代、对齐（第二笔同听先迁）",
          m0["phys_no"] == 14 and m0["generation"] == 3 and m0["align"] == "对齐",
          json.dumps(m0, ensure_ascii=False))
    check("MAIN-CUR-BLOCK", "当前块物14在用、磨损原列=1（第二决定笔在新块计一次）、载荷为甲2新字节",
          w14["kind"] == "在用" and w14["wear"] == 1 and w14["payload"] == "磨顶甲·到阈新字节·甲2",
          f"物14 kind={w14['kind']} wear={w14['wear']} payload={w14['payload']!r}")
    check("MAIN-OLD0", "第一旧块物0残留且次数停在阈5、保留第5笔载荷（可读）",
          w0["kind"] == "残留" and w0["wear"] == 5 and w0["payload"] == "磨顶甲·磨顶第5笔",
          f"物0 kind={w0['kind']} wear={w0['wear']} payload={w0['payload']!r}")
    check("MAIN-OLD13", "第二旧块物13残留且次数停在阈5、保留补磨末笔载荷",
          w13["kind"] == "残留" and w13["wear"] == 5 and w13["payload"] == "磨顶甲·补磨第4笔",
          f"物13 kind={w13['kind']} wear={w13['wear']} payload={w13['payload']!r}")

    # 4. 备块账：初始 13/14/15 三格 → 13、14 先后被迁写占用，物15 被半截样置落空
    spare_phys = sorted(r["phys_no"] for r in spare)
    check("SPARE-FINAL", "备块页终态仅物15（落空）；物13/14 已转在用/残留不在空闲备块",
          spare_phys == [15] and wrow(wear, 15)["kind"] == "落空",
          f"备块页={json.dumps(spare, ensure_ascii=False)}")
    snap_base_spare = load_snap("00-基线-备块")
    check("SPARE-BASELINE-SNAP", "基线快照备块为物13/14/15 三个备用格（纸面格2的抄录来源）",
          snap_base_spare is not None and sorted(r["phys_no"] for r in snap_base_spare) == [13, 14, 15]
          and all(r["kind"] == "备用" for r in snap_base_spare),
          json.dumps([(r["phys_no"], r["kind"]) for r in snap_base_spare or []], ensure_ascii=False))
    snap_p1_map = load_snap("41-磨顶甲-首迁后-映射")
    mp1 = mrow(snap_p1_map, 0) if snap_p1_map else None
    check("PAPER-P1-SNAP", "首迁后快照映射 lba0→物13/第2代（磨前号0→磨后号13 的原件）",
          mp1 == {"id": 1, "media_id": 1, "lba": 0, "phys_no": 13, "generation": 2, "align": "对齐"},
          json.dumps(mp1, ensure_ascii=False))
    snap_p2_map = load_snap("54-磨顶甲-第二决定笔后-映射")
    mp2 = mrow(snap_p2_map, 0) if snap_p2_map else None
    check("PAPER-P2-SNAP", "第二笔后快照映射 lba0→物14/第3代（连续两笔同听法的原件）",
          mp2 is not None and mp2["phys_no"] == 14 and mp2["generation"] == 3 and mp2["align"] == "对齐",
          json.dumps(mp2, ensure_ascii=False))

    # 5. 迁迹总账（按 id 正序核对完整账本；list 接口为 id DESC）
    ledger = sorted(trail, key=lambda t: t["id"])
    expected_ledger = [
        (1, "迁写", 2, 2, 12, "种子迁写"),
        (2, "擦除", None, 0, None, "入队"),
        (3, "磨损先迁", 0, 0, 13, "磨顶甲·到阈新字节·甲1"),
        (4, "擦除", None, 13, None, "入队"),
        (5, "磨损先迁", 0, 13, 14, "磨顶甲·到阈新字节·甲2"),
        (6, "半截", 7, 7, 15, "映射指空"),
        (7, "擦除", None, 7, None, "入队"),
    ]
    actual_ledger = [(t["id"], t["kind"], t.get("lba"), t.get("from_phys"), t.get("to_phys"), t["detail"])
                     for t in ledger]
    check("TRAIL-LEDGER", "迁迹总账与听先迁完全一致（种子+2次磨损先迁+3条擦除入队+1条半截）",
          actual_ledger == expected_ledger,
          "实际=" + json.dumps(actual_ledger, ensure_ascii=False))
    move0 = [t for t in trail if t["kind"] == "磨损先迁" and t.get("lba") == 0]
    check("TRAIL-MOVE-COUNT", "磨顶甲恰有两次‘磨损先迁’事件，无‘直写’冒充、无多余迁写",
          len(move0) == 2 and {t["to_phys"] for t in move0} == {13, 14},
          json.dumps([(t["id"], t["from_phys"], t["to_phys"]) for t in move0], ensure_ascii=False))

    # 6. 未阈6甲控制袋
    m6 = mrow(maps, 6)
    w6 = wrow(wear, 6)
    t6 = [t for t in trail if t.get("lba") == 6]
    check("CTRL-MAP", "未阈6甲 lba6 仍挂物6/第1代/对齐（不得迁）",
          m6["phys_no"] == 6 and m6["generation"] == 1 and m6["align"] == "对齐", json.dumps(m6, ensure_ascii=False))
    check("CTRL-WEAR", "未阈6甲磨损页原列=4（严格未到阈5）、在用、载荷为第4笔",
          w6["wear"] == 4 and w6["kind"] == "在用" and w6["payload"] == "未阈6甲·第4笔",
          f"物6 wear={w6['wear']} kind={w6['kind']}")
    check("CTRL-TRAIL", "未阈6甲无任何迁迹/擦除事件", t6 == [], json.dumps(t6, ensure_ascii=False))

    # 7. 磨顶半6 半截样（单独归档）
    m7 = mrow(maps, 7)
    w7 = wrow(wear, 7)
    w15 = wrow(wear, 15)
    inf7 = [r for r in inflight if r["lba"] == 7]
    cut_t = [t for t in trail if t["kind"] == "半截" and t.get("lba") == 7]
    job7 = [j for j in erase if j["phys_no"] == 7]
    check("HALF-MAP-INFLIGHT", "磨顶半6 映射 lba7→物15/第2代/错位，且在途页有同行",
          m7["phys_no"] == 15 and m7["generation"] == 2 and m7["align"] == "错位"
          and len(inf7) == 1 and inf7[0]["phys_no"] == 15,
          f"map={json.dumps(m7, ensure_ascii=False)} inflight={json.dumps(inf7, ensure_ascii=False)}")
    check("HALF-BLOCKS", "半截样：物7残留/wear5/留半截字节；物15落空/wear0/空",
          w7["kind"] == "残留" and w7["wear"] == 5 and w7["payload"] == "磨顶半6·半截字节"
          and w15["kind"] == "落空" and w15["wear"] == 0 and w15["payload"] == "",
          f"物7={w7['kind']}/{w7['wear']}/{w7['payload']!r}；物15={w15['kind']}/{w15['wear']}")
    check("HALF-TRAIL-ERASE", "半截迁迹 物7→物15；擦除页物7待擦仅旁证（未执行）",
          len(cut_t) == 1 and cut_t[0]["from_phys"] == 7 and cut_t[0]["to_phys"] == 15
          and len(job7) == 1 and job7[0]["state"] == "待擦",
          f"cut={json.dumps(cut_t, ensure_ascii=False)} jobs={json.dumps(job7, ensure_ascii=False)}")
    snap_half_map = load_snap("63-磨顶半6-半截后-映射")
    mh = mrow(snap_half_map, 7) if snap_half_map else None
    check("PAPER-HALF-SNAP", "半截归档快照映射与活页一致（lba7→物15 错位）",
          mh is not None and mh["phys_no"] == 15 and mh["align"] == "错位", json.dumps(mh, ensure_ascii=False))

    # 8. 种子逻辑号2
    m2 = mrow(maps, 2)
    f2 = next(c for c in face if c["phys_no"] == 2)
    f12 = next(c for c in face if c["phys_no"] == 12)
    t2 = [t for t in trail if t.get("lba") == 2]
    check("SEED2-MAP", "种子逻辑号2仍 lba2→物12/第2代/对齐，未被本次带走",
          m2["phys_no"] == 12 and m2["generation"] == 2 and m2["align"] == "对齐", json.dumps(m2, ensure_ascii=False))
    check("SEED2-BLOCKS", "物2仍已坏/旧样2；物12仍在用/迁后2/wear0",
          f2["kind"] == "已坏" and f2["payload"] == "旧样2"
          and f12["kind"] == "在用" and f12["payload"] == "迁后2" and f12["wear"] == 0,
          f"物2={f2['kind']}/{f2['payload']}；物12={f12['kind']}/{f12['payload']}/wear{f12['wear']}")
    check("SEED2-TRAIL", "lba2迁迹仍只有种子 id=1 一条",
          len(t2) == 1 and t2[0]["id"] == 1 and t2[0]["detail"] == "种子迁写",
          json.dumps(t2, ensure_ascii=False))

    # 9. 核读刷新同刷 + 读回回执
    vref = api("/核读/刷新", "POST", {})
    proj_ok = {}
    for lba, expect_phys in ((0, 14), (6, 6), (7, 15), (2, 12)):
        proj = next((v for v in vref if v["kind"] == "册面" and v["ref_id"] == lba), None)
        proj_ok[lba] = proj is not None and proj["projection"].startswith(f"物{expect_phys}·")
    check("VERIFY-REFRESH", "核读刷新后 lba0/6/7/2 册面投影物理号全部跟映射一致",
          all(proj_ok.values()), json.dumps({l: (next((v['projection'] for v in vref if v['kind'] == '册面' and v['ref_id'] == l), None))
                                             for l in (0, 6, 7, 2)}, ensure_ascii=False))
    rb0 = api("/读写/读回", "POST", {"lba": 0})
    rb6 = api("/读写/读回", "POST", {"lba": 6})
    rb7 = api("/读写/读回", "POST", {"lba": 7})
    check("READBACK", "读回回执：磨顶甲物14通过、未阈6甲物6通过、半截lba7如实失败",
          rb0.get("verify") == "通过" and rb0["phys_no"] == 14
          and rb6.get("verify") == "通过" and rb6["phys_no"] == 6
          and rb7.get("verify") == "失败" and rb7["align"] == "错位",
          f"lba0={rb0.get('verify')}/物{rb0['phys_no']}；lba6={rb6.get('verify')}/物{rb6['phys_no']}；lba7={rb7.get('verify')}/物{rb7['phys_no']}/{rb7['align']}")

    # 10. 副卡切卡旁读，再切回
    api("/介质/切换", "POST", {"media_id": 2})
    sub_wear = api("/磨损")
    sub_map = api("/映射")
    sub_trail = api("/迁迹")
    api("/介质/切换", "POST", {"media_id": 1})
    media_after = api("/介质")
    sub_all_zero = len(sub_wear) == 11 and all(r["wear"] == 0 for r in sub_wear)
    sub_data = [r for r in sub_wear if r["phys_no"] < 8]
    sub_map_ok = len(sub_map) == 8 and all(m["phys_no"] == m["lba"] and m["generation"] == 1 for m in sub_map)
    check("SUB-CARD-WEAR", "副卡磨损页11行次数全0（8数据在用+3备备用），主卡场景未改副卡磨损行",
          sub_all_zero and all(r["kind"] == "在用" for r in sub_data)
          and all(r["kind"] == "备用" for r in sub_wear if r["phys_no"] >= 8),
          "wear=" + json.dumps([r["wear"] for r in sub_wear], ensure_ascii=False))
    check("SUB-CARD-MAP-TRAIL", "副卡映射8行同号第1代对齐、迁迹0条；旁读后切回主存卡",
          sub_map_ok and sub_trail == [] and any(m["id"] == 1 and m["active"] == "是" for m in media_after),
          f"副卡映射{len(sub_map)}行/迁迹{len(sub_trail)}条；当前主卡active="
          + str(next((m["active"] for m in media_after if m["id"] == 1), None)))
    snap_sub = load_snap("71-副卡旁读-磨损")
    check("PAPER-SUB-SNAP", "副卡旁读快照与活页一致（11行全0）",
          snap_sub is not None and len(snap_sub) == 11 and all(r["wear"] == 0 for r in snap_sub),
          json.dumps([(r["phys_no"], r["wear"], r["kind"]) for r in snap_sub or []], ensure_ascii=False))

    # 11. 纸面文件齐备且含规定格子
    paper = DIR / "磨顶甲到阈写-纸面记录.md"
    paper_text = paper.read_text(encoding="utf-8") if paper.exists() else ""
    need_markers = ["磨顶甲到阈写", "磨前号 / 磨后号", "格2 · 只记备块空闲是否被减",
                    "格3 · 核对未阈6甲不得迁写", "未阈6甲", "磨顶半6", "种子逻辑号2",
                    "听先迁", "物0", "物13", "物14"]
    missing_markers = [m_ for m_ in need_markers if m_ not in paper_text]
    check("PAPER-FILE", "纸面记录存在且含全部规定格/夹具/抄录号",
          paper.exists() and not missing_markers and len(paper_text) > 3000,
          f"文件={paper} 字节={len(paper_text.encode('utf-8'))}；缺标记={missing_markers}")
    rec_path = DIR / "抄录数据.json"
    if rec_path.exists():
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        rec_reds = [a["id"] for a in rec.get("断言", []) if not a["通过"]]
        final_cross = {x["lba"]: x for x in rec.get("终态核读对拍", [])}
        cross_ok = all(final_cross.get(l, {}).get("映射物理号") == ep
                       and final_cross.get(l, {}).get("一致") for l, ep in ((0, 14), (6, 6), (7, 15), (2, 12)))
        check("PAPER-RECORD-JSON", "抄录数据.json 41项驱动断言全绿，且终态对拍与活页一致",
              len(rec.get("断言", [])) == 41 and not rec_reds and cross_ok,
              f"断言{len(rec.get('断言', []))}条；红={rec_reds}；终态对拍={json.dumps(final_cross, ensure_ascii=False)}")
    else:
        check("PAPER-RECORD-JSON", "抄录数据.json 存在", False, "缺失")

    # 12. 存储层一致性（只读打开 SQLite；重启拉起后这是“映射与磨损表一致”的库内证据）
    if DB.exists():
        try:
            con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
            con.row_factory = sqlite3.Row
            orphan = con.execute(
                "SELECT m.id, m.media_id, m.lba, m.phys_no FROM map_rows m "
                "LEFT JOIN blocks b ON b.media_id=m.media_id AND b.phys_no=m.phys_no "
                "WHERE b.id IS NULL").fetchall()
            rule_lim = con.execute("SELECT wear_limit FROM block_rules ORDER BY id LIMIT 1").fetchone()[0]
            db_m0 = con.execute("SELECT phys_no, generation, align FROM map_rows WHERE media_id=1 AND lba=0").fetchone()
            db_w = con.execute("SELECT kind, wear FROM blocks WHERE media_id=1 AND phys_no=14").fetchone()
            con.close()
            check("DB-CONSIST", "库内无映射孤儿；块规阈值5；lba0→物14/3代/对齐且物14在用wear1",
                  not orphan and rule_lim == 5 and db_m0["phys_no"] == 14 and db_m0["generation"] == 3
                  and db_m0["align"] == "对齐" and db_w["kind"] == "在用" and db_w["wear"] == 1,
                  f"孤儿={[dict(r) for r in orphan]}；阈值={rule_lim}；lba0={dict(db_m0) if db_m0 else None}；物14={dict(db_w) if db_w else None}")
        except Exception as e:  # noqa: BLE001
            check("DB-CONSIST", "只读核对 SQLite 一致性", False, f"{type(e).__name__}: {e}")
    else:
        check("DB-CONSIST", "仿真库文件存在", False, f"{DB} 不存在（可跳过存储层核对）")

    reds = [r for r in results if not r["通过"]]
    verdict = "绿（全部对拍通过）" if not reds else f"红（{len(reds)} 项失败）"
    print(f"\n=== 对拍结论（tag={args.tag}）：{verdict}；共 {len(results)} 项，红 {len(reds)} 项 ===")
    write_report(args.tag, started, verdict=verdict, reds=reds)
    return 0 if not reds else 1


def write_report(tag: str, started: str, verdict: str | None = None, reds: list | None = None,
                 fatal: str | None = None) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    payload = {"tag": tag, "started": started, "finished": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "verdict": verdict or ("先红：" + (fatal or "")), "results": results, "fatal": fatal}
    (DIR / f"对拍结果-{tag}.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f"# 独立对拍结果 · tag={tag}", "",
             f"- 开始（UTC）：{started}",
             f"- 结束（UTC）：{payload['finished']}",
             f"- 对拍入口：`scenario/对拍.py --tag {tag}`（只信活页 API、落盘快照与纸面文件；不依赖驱动内存）",
             f"- **结论：{payload['verdict']}**", ""]
    if fatal:
        lines += [f"## 先红原因", "", f"```", fatal, "```", ""]
    lines += ["| 编号 | 核对项 | 结果 | 明细 |", "| --- | --- | --- | --- |"]
    for r in results:
        lines.append(f"| {r['id']} | {r['核对']} | {'绿' if r['通过'] else '**红**'} | {r['明细'].replace('|', '／')} |")
    (DIR / f"对拍结果-{tag}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"报告已写：{DIR / f'对拍结果-{tag}.md'}")


if __name__ == "__main__":
    sys.exit(main())
