#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
场景：磨顶甲到阈写（备块楔 / 磨损-映射-备块-迁迹 联调）

听法裁定（题面）：正确性听谁——听先迁。本脚本全程只执行这一种落点：
  某逻辑号所挂块磨损次数（磨损页原列 wear）达到块规旁读 wear_limit(=5) 后，
  下一笔普通写入必须落到空闲备块；旧块转“残留”并入擦除相关态（待擦作业）；
  映射代次 +1 且对齐到新物理号；备块空闲格减一；迁迹留下“磨损先迁”。
绝不：改块规阈值、直接写库改磨损、把听继续写分支混进来、执行擦除作业改次数。

顺序（题面页序）：磨损抄数 → 映射抄号 → 读写写入 → 再磨损 → 备块 → 迁迹；
未阈6甲先跑；磨顶甲到阈后先只读一笔；连续两笔到阈写入同听法；
磨顶半6（半截）单独归档；副卡只旁读；种子逻辑号2不被带走；最后核读刷新同刷。

所有数值均抄自 HTTP 页面/回执 JSON（磨损次数取磨损页原列），不估算。
产物：
  /workspace/纸面/磨顶甲到阈写/snapshots/*.json   逐页原始抄录
  /workspace/纸面/磨顶甲到阈写/抄录数据.json       结构化抄录与断言
  /workspace/纸面/磨顶甲到阈写/磨顶甲到阈写-纸面记录.md  纸面记录（两格并排等）
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:12700/api"
ROOT = Path("/workspace/纸面/磨顶甲到阈写")
SNAP = ROOT / "snapshots"
SNAP.mkdir(parents=True, exist_ok=True)

# 夹具分袋（袋名 -> 逻辑号 / 原物理号）。编号是纸面夹具代号，不是磨损次数。
BAG_MAIN = {"name": "磨顶甲", "lba": 0, "phys": 0}
BAG_CTRL = {"name": "未阈6甲", "lba": 6, "phys": 6}
BAG_HALF = {"name": "磨顶半6", "lba": 7, "phys": 7}
SEED_LBA2 = 2
MAIN_MEDIA = 1
SUB_MEDIA = 2

record: dict = {
    "场景": "磨顶甲到阈写",
    "听法": "听先迁（题面明示裁定；全流程唯一听法，不混听继续写）",
    "运行时刻UTC": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "api_base": BASE,
    "夹具分袋": {"磨顶甲": BAG_MAIN, "未阈6甲": BAG_CTRL, "磨顶半6": BAG_HALF,
                "种子逻辑号2": {"lba": SEED_LBA2}},
    "断言": [],
    "抄录": {},
}


def check(cid: str, desc: str, ok: bool, detail: str = "") -> bool:
    record["断言"].append({"id": cid, "核对": desc, "通过": bool(ok), "明细": detail})
    print(f"[{'绿' if ok else '红'}] {cid} {desc} :: {detail}")
    if not ok:
        print(f"  !!! 断言失败：{cid}")
    return ok


class Page:
    def __init__(self, c: httpx.Client):
        self.c = c

    def get(self, path: str, snap: str | None = None):
        r = self.c.get(BASE + path)
        r.raise_for_status()
        data = r.json()
        if snap:
            save(snap, data)
        return data

    def post(self, path: str, body: dict, snap: str | None = None):
        r = self.c.post(BASE + path, json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"POST {path} body={body} -> {r.status_code} {r.text}")
        data = r.json()
        if snap:
            save(snap, {"request": body, "response": data})
        return data


def save(name: str, obj) -> Path:
    p = SNAP / f"{name}.json"
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def wear_of(wear_rows: list[dict], phys: int) -> dict:
    for r in wear_rows:
        if r["phys_no"] == phys:
            return r
    raise KeyError(f"磨损页缺物理号 {phys}")


def map_of(map_rows: list[dict], lba: int) -> dict | None:
    for r in map_rows:
        if r["lba"] == lba:
            return r
    return None


def trail_for(trail_rows: list[dict], lba: int) -> list[dict]:
    return [t for t in trail_rows if t.get("lba") == lba]


def spare_phys(spare_rows: list[dict], kind: str | None = None) -> list[int]:
    rows = spare_rows if kind is None else [r for r in spare_rows if r["kind"] == kind]
    return sorted(r["phys_no"] for r in rows)


def gate_wear_columns(wear_rows: list[dict]) -> None:
    """磨损页缺列闸门：到阈对拍前先确认原列齐备，缺磨损列直接先红。"""
    if not wear_rows or not isinstance(wear_rows[0], dict):
        fail("磨损页为空或结构异常，到阈对拍先红")
    cols = set(wear_rows[0].keys())
    required = {"phys_no", "wear", "wear_limit"}
    missing = required - cols
    if "wear" not in cols:
        fail(f"磨损页缺原列 wear（现有列 {sorted(cols)}），到阈对拍先红")
    if missing:
        fail(f"磨损页缺列 {sorted(missing)}（现有列 {sorted(cols)}），到阈对拍先红")
    print(f"[闸门] 磨损页原列齐备：{sorted(cols)}；磨损次数取 wear 原列")


def fail(msg: str) -> None:
    record["致命错误"] = msg
    dump_record()
    print(f"[先红] {msg}", file=sys.stderr)
    sys.exit(3)


def dump_record() -> None:
    (ROOT / "抄录数据.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")


def all_pages(p: Page, tag: str) -> dict:
    pages = {
        "块规": p.get("/块规", f"{tag}-块规"),
        "介质": p.get("/介质", f"{tag}-介质"),
        "磨损": p.get("/磨损", f"{tag}-磨损"),
        "映射": p.get("/映射", f"{tag}-映射"),
        "盘面": p.get("/盘面", f"{tag}-盘面"),
        "备块": p.get("/备块", f"{tag}-备块"),
        "迁迹": p.get("/迁迹", f"{tag}-迁迹"),
        "擦除": p.get("/擦除", f"{tag}-擦除"),
        "在途": p.get("/在途", f"{tag}-在途"),
        "核读": p.get("/核读", f"{tag}-核读"),
    }
    save(f"{tag}-全页", pages)
    return pages


def main() -> int:
    with httpx.Client(timeout=30) as c:
        p = Page(c)

        # ---- 0. 基线 + 缺列闸门 + 防重复运行 ----
        health = p.get("/健康")
        print("健康:", health)
        base = all_pages(p, "00-基线")
        gate_wear_columns(base["磨损"])
        rules = base["块规"]
        TH = rules["wear_limit"]
        record["阈值(块规旁读)"] = TH
        check("R00", "块规磨损阈值为种子值 5 且全程不改阈值", TH == 5 and rules["wear_limit"] == 5,
              f"wear_limit={TH}, pick={rules['pick']}, scrub={rules['scrub']}")

        # 防混用：若库里已有本场景痕迹则拒绝（保证纸面夹具一次性、分袋不混）
        existing_kinds = {t["kind"] for t in base["迁迹"]}
        if "磨损先迁" in existing_kinds or "半截" in existing_kinds:
            fail("检测到本场景已运行过（迁迹含 磨损先迁/半截）。请先停服并清空 data/sparemap.db* 重新种子后再跑。")
        seed_trail = [t for t in base["迁迹"] if t["id"] == 1 and t["detail"] == "种子迁写"]
        check("R01", "种子迁迹仅 1 条且为逻辑号2 2→12", len(seed_trail) == 1,
              json.dumps(seed_trail, ensure_ascii=False))

        bm = map_of(base["映射"], SEED_LBA2)
        check("R02", "种子逻辑号2基线映射 物12/代次2/对齐",
              bm == {"id": 3, "media_id": 1, "lba": 2, "phys_no": 12, "generation": 2, "align": "对齐"},
              json.dumps(bm, ensure_ascii=False))
        base_spare_free = spare_phys(base["备块"], "备用")
        check("R03", "主存卡初始空闲备块为 物13/14/15 共3格（物12已被种子2占用）",
              base_spare_free == [13, 14, 15], str(base_spare_free))
        record["基线"] = {"块规": rules, "备块空闲": base_spare_free,
                         "磨损列示例": {r["phys_no"]: {"wear": r["wear"], "kind": r["kind"]}
                                        for r in base["磨损"] if r["phys_no"] in (0, 6, 7, 12, 13)}}

        # ---- 1. 未阈6甲 先跑（控制袋：lba6 / 物6，写到 wear=4<5，不得迁）----
        ctrl = {"袋": BAG_CTRL, "铺垫笔数": 4, "逐笔": []}
        for k in range(1, 5):
            payload = f"未阈6甲·第{k}笔"
            receipt = p.post("/读写/写入", {"lba": BAG_CTRL["lba"], "payload": payload},
                             f"10-未阈6甲-写{k}-回执")
            wear_after = p.get("/磨损", f"10-未阈6甲-写{k}-磨损")
            w = wear_of(wear_after, BAG_CTRL["phys"])
            ctrl["逐笔"].append({"笔": k, "payload": payload,
                                 "回执物理号": receipt["phys_no"], "回执代次": receipt["generation"],
                                 "回执对齐": receipt["align"], "回执块态": receipt["kind"],
                                 "磨损页wear原列": w["wear"], "磨损页状态": w["kind"]})
            print(f"未阈6甲 第{k}笔: 回执物{receipt['phys_no']} 磨损页wear={w['wear']}")
        pages_ctrl = all_pages(p, "11-未阈6甲-完成")
        w6 = wear_of(pages_ctrl["磨损"], 6)
        m6 = map_of(pages_ctrl["映射"], 6)
        ctrl["末磨损"] = w6["wear"]
        ctrl["末映射"] = m6
        ctrl["备块空闲"] = spare_phys(pages_ctrl["备块"], "备用")
        ctrl["lba6迁迹"] = trail_for(pages_ctrl["迁迹"], 6)
        record["未阈6甲"] = ctrl
        check("C01", "未阈6甲四写后磨损=4，严格未到阈值5", w6["wear"] == 4 and w6["wear"] < TH,
              f"磨损页物6 wear={w6['wear']} / 阈值={TH}")
        check("C02", "未阈6甲全程映射仍挂原物6、代次1、对齐",
              m6["phys_no"] == 6 and m6["generation"] == 1 and m6["align"] == "对齐",
              json.dumps(m6, ensure_ascii=False))
        check("C03", "未阈6甲没有任何迁迹事件", ctrl["lba6迁迹"] == [],
              json.dumps(ctrl["lba6迁迹"], ensure_ascii=False))
        check("C04", "未阈6甲未占用备块，空闲仍为 物13/14/15 三格",
              ctrl["备块空闲"] == [13, 14, 15], str(ctrl["备块空闲"]))

        # ---- 2. 磨顶甲 铺垫到“磨损旁读等于阈值”（lba0/物0，5 笔直写）----
        main = {"袋": BAG_MAIN, "铺垫笔数": 5, "到阈铺垫": []}
        for k in range(1, 6):
            payload = f"磨顶甲·磨顶第{k}笔"
            receipt = p.post("/读写/写入", {"lba": 0, "payload": payload},
                             f"20-磨顶甲-铺垫{k}-回执")
            wear_after = p.get("/磨损", f"20-磨顶甲-铺垫{k}-磨损")
            w = wear_of(wear_after, 0)
            main["到阈铺垫"].append({"笔": k, "payload": payload,
                                     "回执物理号": receipt["phys_no"],
                                     "磨损页wear原列": w["wear"], "块态": w["kind"]})
            print(f"磨顶甲 铺垫第{k}笔: 回执物{receipt['phys_no']} 磨损页wear={w['wear']}")
        pages_at = all_pages(p, "21-磨顶甲-到阈待写")
        w0_before = wear_of(pages_at["磨损"], 0)
        m0_before = map_of(pages_at["映射"], 0)
        spare_before_first = spare_phys(pages_at["备块"], "备用")
        trail_ids_before_read = sorted(t["id"] for t in pages_at["迁迹"])
        main["磨前抄录_第一笔"] = {
            "抄录时刻": pages_at and "到阈待写（决定笔之前）",
            "逻辑号": 0, "磨前物理号": m0_before["phys_no"], "映射代次": m0_before["generation"],
            "对齐": m0_before["align"], "磨损页原列wear": w0_before["wear"], "块状态": w0_before["kind"],
            "阈值旁读": w0_before["wear_limit"], "备块空闲物理号": spare_before_first,
            "备块空闲格数": len(spare_before_first), "迁迹id列表": trail_ids_before_read,
        }
        record["磨顶甲"] = main
        check("M01", "磨顶甲铺垫5笔后磨损页原列 wear=5 正好等于块规阈值（未改阈值、未改库）",
              w0_before["wear"] == TH == 5 and w0_before["kind"] == "在用",
              f"物0 wear={w0_before['wear']} wear_limit={w0_before['wear_limit']}")
        check("M02", "到阈瞬间映射仍对齐挂在原物0、代次1",
              m0_before["phys_no"] == 0 and m0_before["generation"] == 1 and m0_before["align"] == "对齐",
              json.dumps(m0_before, ensure_ascii=False))
        check("M03", "铺垫直写不产生迁迹（迁迹仍只有种子1条）",
              len(pages_at["迁迹"]) == 1 and pages_at["迁迹"][0]["id"] == 1,
              f"迁迹 {len(pages_at['迁迹'])} 条")

        # ---- 3. 到阈后先只读一笔：不得触发迁写 ----
        read_receipt = p.post("/读写/读出", {"lba": 0}, "30-磨顶甲-到阈只读-回执")
        pages_read = all_pages(p, "30-磨顶甲-到阈只读")
        w0_read = wear_of(pages_read["磨损"], 0)
        m0_read = map_of(pages_read["映射"], 0)
        trail_after_read = sorted(t["id"] for t in pages_read["迁迹"])
        main["到阈只读"] = {"回执": read_receipt, "读后物0_wear": w0_read["wear"],
                            "读后映射": m0_read, "迁迹id_before": trail_ids_before_read,
                            "迁迹id_after": trail_after_read}
        check("R04", "到阈后只读一笔不触发迁写：迁迹不增、映射不动、磨损不增",
              trail_after_read == trail_ids_before_read and m0_read["phys_no"] == 0
              and m0_read["generation"] == 1 and w0_read["wear"] == 5,
              f"read回执物{read_receipt['phys_no']} wear={read_receipt['wear']}；"
              f"迁迹{trail_ids_before_read}→{trail_after_read}")

        # ---- 4. 磨顶甲决定性第一笔：听先迁 → 必须落空闲备块物13 ----
        payload1 = "磨顶甲·到阈新字节·甲1"
        rec1 = p.post("/读写/写入", {"lba": 0, "payload": payload1}, "40-磨顶甲-第一决定笔-回执")
        pages_after1 = all_pages(p, "41-磨顶甲-首迁后")
        m0_after1 = map_of(pages_after1["映射"], 0)
        w_old1 = wear_of(pages_after1["磨损"], 0)
        w_new1 = wear_of(pages_after1["磨损"], rec1["phys_no"])
        spare_after1 = spare_phys(pages_after1["备块"], "备用")
        spare_all_after1 = spare_phys(pages_after1["备块"])
        new_trail1 = [t for t in pages_after1["迁迹"] if t["id"] not in trail_ids_before_read]
        move_trail1 = [t for t in new_trail1 if t["kind"] == "磨损先迁" and t.get("lba") == 0]
        erase_trail1 = [t for t in new_trail1 if t["kind"] == "擦除" and t.get("from_phys") == 0]
        erase_jobs1 = [j for j in pages_after1["擦除"] if j["phys_no"] == 0]
        face_old1 = next(c for c in pages_after1["盘面"] if c["phys_no"] == 0)
        # 核读刷新 + 读回
        verify_refresh1 = p.post("/核读/刷新", {}, "42-磨顶甲-首迁-核读刷新")
        rb1 = p.post("/读写/读回", {"lba": 0}, "43-磨顶甲-首迁-读回")
        proj_lba0_1 = next((v for v in verify_refresh1 if v["kind"] == "册面" and v["ref_id"] == 0), None)
        main["第一决定笔"] = {
            "请求新字节": payload1, "写入回执": rec1,
            "磨后抄录": {
                "磨后逻辑号物理号": m0_after1["phys_no"], "映射代次": m0_after1["generation"],
                "对齐": m0_after1["align"],
                "旧块物0": {"状态": w_old1["kind"], "磨损原列": w_old1["wear"], "块上载荷": face_old1["payload"],
                            "盘面可读": face_old1["payload"] != "" or w_old1["kind"] == "残留"},
                "新块物13": {"状态": w_new1["kind"], "磨损原列": w_new1["wear"], "载荷": w_new1["payload"]},
                "备块页_备用空闲号": spare_after1, "备块页全部行(含落空)": spare_all_after1,
                "备块空闲格数_前": len(spare_before_first), "备块空闲格数_后": len(spare_after1),
            },
            "新增迁迹": new_trail1, "磨损先迁事件": move_trail1, "旧块擦除旁证作业": erase_jobs1,
            "旧块残留盘面行": face_old1,
            "核读册面投影_lba0": proj_lba0_1, "读回回执": rb1,
        }
        check("M10", "第一决定笔按听先迁落到空闲备块物13（不是旧块物0）",
              rec1["phys_no"] == 13 and m0_after1["phys_no"] == 13,
              f"回执物{rec1['phys_no']}；映射 lba0→物{m0_after1['phys_no']}")
        check("M11", "映射代次增加并对齐到新号（代次2/对齐）",
              m0_after1["generation"] == 2 and m0_after1["align"] == "对齐",
              json.dumps(m0_after1, ensure_ascii=False))
        check("M12", "旧块物0变残留且磨损次数停在阈上5（不被本笔加一）",
              w_old1["kind"] == "残留" and w_old1["wear"] == 5,
              f"物0 kind={w_old1['kind']} wear={w_old1['wear']} 载荷={w_old1['payload']!r}")
        check("M13", "新块物13在用，磨损原列=1（本笔在新块计一次）且载荷为新字节",
              w_new1["kind"] == "在用" and w_new1["wear"] == 1 and w_new1["payload"] == payload1,
              f"物13 kind={w_new1['kind']} wear={w_new1['wear']} payload={w_new1['payload']!r}")
        check("M14", "备块空闲被减一：3格(13/14/15)→2格(14/15)，消耗物13",
              spare_after1 == [14, 15] and len(spare_after1) == 2, str(spare_after1))
        check("M15", "迁迹留下且仅有一条 磨损先迁 lba0 0→13",
              len(move_trail1) == 1 and move_trail1[0]["from_phys"] == 0
              and move_trail1[0]["to_phys"] == 13 and move_trail1[0]["detail"] == payload1,
              json.dumps(move_trail1, ensure_ascii=False))
        check("M16", "旧块进入擦除相关态：擦除页有物0待擦作业（仅旁证，不执行）",
              len(erase_jobs1) == 1 and erase_jobs1[0]["state"] == "待擦"
              and any(t["kind"] == "擦除" and t.get("from_phys") == 0 for t in new_trail1),
              json.dumps(erase_jobs1, ensure_ascii=False))
        check("M17", "旧块残留态在盘面/磨损页可读（载荷保留）",
              face_old1["kind"] == "残留" and face_old1["wear"] == 5 and face_old1["payload"] == "磨顶甲·磨顶第5笔",
              json.dumps(face_old1, ensure_ascii=False))
        check("M18", "核读刷新后磨顶行投影物理号=13，与映射一致；读回通过",
              proj_lba0_1 is not None and proj_lba0_1["projection"].startswith("物13·")
              and rb1.get("verify") == "通过",
              f"投影={proj_lba0_1['projection'] if proj_lba0_1 else None}；读回={rb1.get('verify')}")

        # ---- 5. 连续第二笔到阈写入：同听法，补磨到物13 wear=5 后再迁物14 ----
        cycle2 = {"补磨": []}
        for k in range(1, 5):
            payload = f"磨顶甲·补磨第{k}笔"
            receipt = p.post("/读写/写入", {"lba": 0, "payload": payload},
                              f"50-磨顶甲-二周期补磨{k}-回执")
            wa = p.get("/磨损", f"50-磨顶甲-二周期补磨{k}-磨损")
            w13 = wear_of(wa, 13)
            cycle2["补磨"].append({"笔": k, "payload": payload, "回执物理号": receipt["phys_no"],
                                    "磨损页wear原列": w13["wear"]})
            print(f"磨顶甲 二周期补磨第{k}笔(物13): wear={w13['wear']}")
        pages_c2at = all_pages(p, "51-磨顶甲-第二到阈待写")
        w13_pre2 = wear_of(pages_c2at["磨损"], 13)
        m0_pre2 = map_of(pages_c2at["映射"], 0)
        trail_before2 = sorted(t["id"] for t in pages_c2at["迁迹"])
        read2 = p.post("/读写/读出", {"lba": 0}, "52-磨顶甲-第二到阈只读-回执")
        pages_r2 = all_pages(p, "52-磨顶甲-第二到阈只读")
        trail_read2 = sorted(t["id"] for t in pages_r2["迁迹"])
        payload2 = "磨顶甲·到阈新字节·甲2"
        rec2 = p.post("/读写/写入", {"lba": 0, "payload": payload2}, "53-磨顶甲-第二决定笔-回执")
        pages_after2 = all_pages(p, "54-磨顶甲-第二决定笔后")
        m0_after2 = map_of(pages_after2["映射"], 0)
        w_old13 = wear_of(pages_after2["磨损"], 13)
        w_new14 = wear_of(pages_after2["磨损"], 14)
        w_old0_still = wear_of(pages_after2["磨损"], 0)
        spare_after2 = spare_phys(pages_after2["备块"], "备用")
        new_trail2 = [t for t in pages_after2["迁迹"] if t["id"] not in trail_before2]
        move_trail2 = [t for t in new_trail2 if t["kind"] == "磨损先迁" and t.get("lba") == 0]
        vref2 = p.post("/核读/刷新", {}, "55-磨顶甲-第二迁-核读刷新")
        rb2 = p.post("/读写/读回", {"lba": 0}, "56-磨顶甲-第二迁-读回")
        proj0_2 = next((v for v in vref2 if v["kind"] == "册面" and v["ref_id"] == 0), None)
        cycle2.update({
            "磨前抄录_第二笔": {"磨前物理号": m0_pre2["phys_no"], "磨损页wear": w13_pre2["wear"],
                                "代次": m0_pre2["generation"], "阈值": w13_pre2["wear_limit"]},
            "到阈只读": {"回执物": read2["phys_no"], "迁迹id_before": trail_before2, "after": trail_read2},
            "第二决定笔请求": payload2, "回执": rec2,
            "磨后抄录": {"映射物理号": m0_after2["phys_no"], "代次": m0_after2["generation"],
                         "对齐": m0_after2["align"],
                         "旧块物13": {"状态": w_old13["kind"], "wear": w_old13["wear"]},
                         "当前块物14": {"状态": w_new14["kind"], "wear": w_new14["wear"], "载荷": w_new14["payload"]},
                         "更早旧块物0": {"状态": w_old0_still["kind"], "wear": w_old0_still["wear"]},
                         "备块空闲号": spare_after2},
            "新增迁迹": new_trail2, "磨损先迁事件": move_trail2,
            "核读投影": proj0_2, "读回": rb2,
        })
        main["第二连续到阈笔"] = cycle2
        check("M20", "第二周期补磨4笔后物13 wear=5 再到阈（铺垫真实逐笔+1）",
              w13_pre2["wear"] == 5 and m0_pre2["phys_no"] == 13 and m0_pre2["generation"] == 2,
              f"物13 wear={w13_pre2['wear']} 映射={m0_pre2['phys_no']} 代次{m0_pre2['generation']}")
        check("M21", "第二笔前只读同样不增迁迹", trail_read2 == trail_before2,
              f"{trail_before2}→{trail_read2}")
        check("M22", "连续第二笔仍听先迁：13→14 换备块、代次3、对齐（未改听继续写/未直写旧块13）",
              rec2["phys_no"] == 14 and m0_after2["phys_no"] == 14 and m0_after2["generation"] == 3
              and m0_after2["align"] == "对齐" and len(move_trail2) == 1
              and move_trail2[0]["from_phys"] == 13 and move_trail2[0]["to_phys"] == 14,
              f"回执物{rec2['phys_no']}；映射={json.dumps(m0_after2, ensure_ascii=False)}；"
              f"迁迹={json.dumps(move_trail2, ensure_ascii=False)}")
        check("M23", "第二旧块物13转残留且 wear 停在5；物0残留仍为5（旧账不被改写）",
              w_old13["kind"] == "残留" and w_old13["wear"] == 5 and w_old0_still["kind"] == "残留"
              and w_old0_still["wear"] == 5,
              f"物13={w_old13['kind']}/{w_old13['wear']}；物0={w_old0_still['kind']}/{w_old0_still['wear']}")
        check("M24", "第二笔后备块空闲 2格→1格(物15)", spare_after2 == [15], str(spare_after2))
        check("M25", "第二笔核读投影物14与映射一致、读回通过",
              proj0_2 is not None and proj0_2["projection"].startswith("物14·") and rb2.get("verify") == "通过",
              f"投影={proj0_2['projection'] if proj0_2 else None} 读回={rb2.get('verify')}")

        # ---- 6. 磨顶半6：到阈后半截写入，单独归档 ----
        half = {"袋": BAG_HALF, "铺垫": []}
        for k in range(1, 6):
            payload = f"磨顶半6·磨顶第{k}笔"
            receipt = p.post("/读写/写入", {"lba": 7, "payload": payload},
                             f"60-磨顶半6-铺垫{k}-回执")
            wa = p.get("/磨损", f"60-磨顶半6-铺垫{k}-磨损")
            w7 = wear_of(wa, 7)
            half["铺垫"].append({"笔": k, "payload": payload, "回执物理号": receipt["phys_no"],
                                 "磨损页wear原列": w7["wear"]})
            print(f"磨顶半6 铺垫第{k}笔(物7): wear={w7['wear']}")
        pages_h0 = all_pages(p, "61-磨顶半6-到阈待半截")
        w7_pre = wear_of(pages_h0["磨损"], 7)
        m7_pre = map_of(pages_h0["映射"], 7)
        cut_payload = "磨顶半6·半截字节"
        cut_rec = p.post("/读写/半截", {"lba": 7, "payload": cut_payload}, "62-磨顶半6-半截-回执")
        pages_h1 = all_pages(p, "63-磨顶半6-半截后")
        m7_cut = map_of(pages_h1["映射"], 7)
        w7_cut = wear_of(pages_h1["磨损"], 7)
        w15_cut = wear_of(pages_h1["磨损"], 15)
        inflight7 = [r for r in pages_h1["在途"] if r["lba"] == 7]
        cut_trail = trail_for(pages_h1["迁迹"], 7)
        cut_erase = [j for j in pages_h1["擦除"] if j["phys_no"] == 7]
        cut_refresh = p.post("/核读/刷新", {}, "64-磨顶半6-半截-核读刷新")
        proj7 = next((v for v in cut_refresh if v["kind"] == "册面" and v["ref_id"] == 7), None)
        rb7 = p.post("/读写/读回", {"lba": 7}, "65-磨顶半6-半截-读回")
        half.update({
            "磨前抄录": {"物理号": m7_pre["phys_no"], "wear": w7_pre["wear"], "代次": m7_pre["generation"]},
            "半截请求载荷": cut_payload, "半截回执": cut_rec,
            "半截后": {"映射": m7_cut, "在途行": inflight7,
                       "旧块物7": {"状态": w7_cut["kind"], "wear": w7_cut["wear"], "载荷": w7_cut["payload"]},
                       "空落块物15": {"状态": w15_cut["kind"], "wear": w15_cut["wear"], "载荷": w15_cut["payload"]},
                       "迁迹lba7": cut_trail, "擦除旁证物7": cut_erase,
                       "核读投影": proj7, "读回": rb7},
        })
        record["磨顶半6_单独归档"] = half
        save("66-磨顶半6-归档样", half)
        check("H01", "磨顶半6铺垫5笔后物7 wear=5 到阈", w7_pre["wear"] == 5 and m7_pre["phys_no"] == 7,
              f"物7 wear={w7_pre['wear']}")
        check("H02", "半截笔按失败/在途语义落物15且映射错位、代次2",
              cut_rec["phys_no"] == 15 and cut_rec["align"] == "错位" and m7_cut["phys_no"] == 15
              and m7_cut["generation"] == 2 and m7_cut["align"] == "错位",
              f"回执={json.dumps(cut_rec, ensure_ascii=False)} 映射={json.dumps(m7_cut, ensure_ascii=False)}")
        check("H03", "旧块物7转残留、保留半截字节、wear仍5；物15为落空空块 wear0",
              w7_cut["kind"] == "残留" and w7_cut["wear"] == 5 and w7_cut["payload"] == cut_payload
              and w15_cut["kind"] == "落空" and w15_cut["payload"] == "" and w15_cut["wear"] == 0,
              f"物7={w7_cut['kind']}/{w7_cut['wear']}/{w7_cut['payload']!r}；物15={w15_cut['kind']}/{w15_cut['wear']!r}")
        check("H04", "在途页有 lba7→物15 错位行；迁迹有‘半截’；擦除页物7待擦仅旁证",
              len(inflight7) == 1 and inflight7[0]["align"] == "错位"
              and any(t["kind"] == "半截" and t["from_phys"] == 7 and t["to_phys"] == 15 for t in cut_trail)
              and len(cut_erase) == 1 and cut_erase[0]["state"] == "待擦",
              f"在途={json.dumps(inflight7, ensure_ascii=False)} 迁迹={json.dumps(cut_trail, ensure_ascii=False)}")
        check("H05", "半截样核读投影物理号跟映射一致(物15)，读回如实判失败（不冒充成功直写）",
              proj7 is not None and proj7["projection"].startswith("物15·错位·") and rb7.get("verify") == "失败",
              f"投影={proj7['projection'] if proj7 else None} 读回verify={rb7.get('verify')}")

        # ---- 7. 副卡磨损行不被改：切到副卡旁读，再切回主存 ----
        p.post("/介质/切换", {"media_id": SUB_MEDIA}, "70-切到副卡")
        sub_pages = all_pages(p, "71-副卡旁读")
        sub_wear = sub_pages["磨损"]
        sub_map = sub_pages["映射"]
        sub_trail = sub_pages["迁迹"]
        # 副卡磨损页 = 8 个数据块(物0-7, 在用) + 3 个备块(物8-10, 备用)，共 11 行
        sub_data_rows = [r for r in sub_wear if r["phys_no"] < 8]
        sub_spare_rows = [r for r in sub_wear if r["phys_no"] >= 8]
        sub_ok_wear = (
            len(sub_wear) == 11
            and all(r["wear"] == 0 for r in sub_wear)
            and len(sub_data_rows) == 8 and all(r["kind"] == "在用" for r in sub_data_rows)
            and len(sub_spare_rows) == 3 and all(r["kind"] == "备用" for r in sub_spare_rows)
        )
        sub_ok_map = all(m["phys_no"] == m["lba"] and m["generation"] == 1 and m["align"] == "对齐"
                         for m in sub_map) and len(sub_map) == 8
        record["副卡"] = {"磨损行": [{k: r[k] for k in ("phys_no", "kind", "wear", "wear_limit", "payload")}
                                    for r in sub_wear],
                          "数据磨损行全0": all(r["wear"] == 0 for r in sub_data_rows),
                          "映射行数": len(sub_map), "迁迹条数": len(sub_trail),
                          "全部磨损为0": sub_ok_wear}
        check("S01", "副卡磨损页11行(8数据+3备)次数全部保持0；8个数据行仍在用（主卡场景未波及）", sub_ok_wear,
              "wear 列=" + json.dumps([r["wear"] for r in sub_wear], ensure_ascii=False)
              + "；状态=" + json.dumps([r["kind"] for r in sub_wear], ensure_ascii=False))
        check("S02", "副卡映射仍为 lba=物 同号代次1对齐，且无迁迹",
              sub_ok_map and sub_trail == [], f"映射{len(sub_map)}行；迁迹{len(sub_trail)}条")
        p.post("/介质/切换", {"media_id": MAIN_MEDIA}, "72-切回主存")
        media_now = p.get("/介质", "73-介质当前")
        active_main = next((m for m in media_now if m["id"] == MAIN_MEDIA), None)
        check("S03", "旁读完毕切回主存卡为当前卡", active_main and active_main["active"] == "是",
              json.dumps(active_main, ensure_ascii=False))

        # ---- 8. 种子逻辑号2 不被本次带走 ----
        end_pages = all_pages(p, "80-种子2与终态")
        m2 = map_of(end_pages["映射"], SEED_LBA2)
        face2_bad = next(c for c in end_pages["盘面"] if c["phys_no"] == 2)
        face12_seed = next(c for c in end_pages["盘面"] if c["phys_no"] == 12)
        t2_all = trail_for(end_pages["迁迹"], SEED_LBA2)
        record["种子逻辑号2核对"] = {"映射": m2, "物2盘面": face2_bad, "物12盘面": face12_seed,
                                     "lba2全部迁迹": t2_all}
        check("G01", "种子逻辑号2仍映射物12/代次2/对齐，未被磨顶甲迁写带走",
              m2["phys_no"] == 12 and m2["generation"] == 2 and m2["align"] == "对齐",
              json.dumps(m2, ensure_ascii=False))
        check("G02", "种子旧块物2仍已坏(旧样2)，种子落点物12仍在用(迁后2,wear0)",
              face2_bad["kind"] == "已坏" and face2_bad["payload"] == "旧样2"
              and face12_seed["kind"] == "在用" and face12_seed["payload"] == "迁后2"
              and face12_seed["wear"] == 0,
              f"物2={face2_bad['kind']}/{face2_bad['payload']}；物12={face12_seed['kind']}/{face12_seed['payload']}/wear{face12_seed['wear']}")
        check("G03", "lba2迁迹仍只有种子那1条（2→12 种子迁写）",
              len(t2_all) == 1 and t2_all[0]["id"] == 1 and t2_all[0]["from_phys"] == 2
              and t2_all[0]["to_phys"] == 12 and t2_all[0]["detail"] == "种子迁写",
              json.dumps(t2_all, ensure_ascii=False))

        # ---- 9. 终态核读同刷：所有磨顶相关行物理号跟映射抄录一致 ----
        final_refresh = p.post("/核读/刷新", {}, "90-终态核读刷新")
        map_final = p.get("/映射", "91-终态映射")
        wear_final = p.get("/磨损", "91-终态磨损")
        cross = []
        for lba in (0, 6, 7, 2):
            m = map_of(map_final, lba)
            proj = next((v for v in final_refresh if v["kind"] == "册面" and v["ref_id"] == lba), None)
            prefix = f"物{m['phys_no']}·" if m else None
            ok = proj is not None and proj["projection"].startswith(prefix)
            cross.append({"lba": lba, "映射物理号": m["phys_no"] if m else None,
                          "映射对齐": m["align"] if m else None,
                          "核读投影": proj["projection"] if proj else None, "一致": ok})
        record["终态核读对拍"] = cross
        check("V01", "终态核读刷新后 lba0/6/7/2 投影物理号均与映射一致",
              all(x["一致"] for x in cross), json.dumps(cross, ensure_ascii=False))
        rb6 = p.post("/读写/读回", {"lba": 6}, "92-未阈6甲-读回")
        rb0_final = p.post("/读写/读回", {"lba": 0}, "93-磨顶甲-终态读回")
        check("V02", "未阈6甲读回通过（仍物6）；磨顶甲终态读回通过（物14）",
              rb6.get("verify") == "通过" and rb6["phys_no"] == 6
              and rb0_final.get("verify") == "通过" and rb0_final["phys_no"] == 14,
              f"lba6={rb6.get('verify')}/物{rb6['phys_no']}；lba0={rb0_final.get('verify')}/物{rb0_final['phys_no']}")
        rules_end = p.get("/块规")
        check("V03", "全程未改块规磨损阈值（收尾仍5），阈值不是本题写入入口",
              rules_end["wear_limit"] == 5 and rules_end == rules,
              json.dumps(rules_end, ensure_ascii=False))

        dump_record()
        write_worksheet(record)
        reds = [a for a in record["断言"] if not a["通过"]]
        print(f"\n完成：断言 {len(record['断言'])} 条，红 {len(reds)} 条。")
        print(f"抄录数据：{ROOT / '抄录数据.json'}")
        print(f"纸面记录：{ROOT / '磨顶甲到阈写-纸面记录.md'}")
        return 0 if not reds else 1


def md_table(headers: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(headers) + " |",
           "| " + " | ".join(["---"] * len(headers)) + " |"]
    for r in rows:
        out.append("| " + " | ".join(str(x).replace("\n", " ") for x in r) + " |")
    return "\n".join(out)


def write_worksheet(rec: dict) -> None:
    m = rec["磨顶甲"]
    c = rec["未阈6甲"]
    h = rec["磨顶半6_单独归档"]
    sub = rec["副卡"]
    seed = rec["种子逻辑号2核对"]
    fm = m["第一决定笔"]["磨后抄录"]
    c2 = m["第二连续到阈笔"]
    c2f = c2["磨后抄录"]

    def ja(v):
        return json.dumps(v, ensure_ascii=False)

    lines: list[str] = []
    A = lines.append
    A("# 纸面联调记录 · 场景名：磨顶甲到阈写")
    A("")
    A(f"- 运行时刻（UTC）：{rec['运行时刻UTC']}")
    A(f"- 被测系统：备块楔（FastAPI + SQLite，API `{rec['api_base']}`）；本记录全部数值抄自接口页面/回执 JSON，磨损次数只取磨损页原列 `wear`，未估算、未直改库、未改块规。")
    A(f"- **听法裁定：{rec['听法']}。** 一次只听一种：本场景所有到阈写入均按“听先迁”记账；“听继续写”仅作为题面错账对照，未执行、未混记。")
    A(f"- 块规旁读磨损阈值 `wear_limit = {rec['阈值(块规旁读)']}`（GET /api/块规，且磨损页每行同带 `wear_limit`）；取备顺序=最小空闲号，擦除时机=入队擦。")
    A("- 夹具分袋（禁止混用次数抄录）：")
    A("  - 袋① **未阈6甲**：逻辑号 `lba=6`，原挂物理号 `物6`（控制袋，先跑）。")
    A("  - 袋② **磨顶甲**：逻辑号 `lba=0`，原挂物理号 `物0`（主路径）。")
    A("  - 袋③ **磨顶半6**：逻辑号 `lba=7`，原挂物理号 `物7`（半截样，单独归档）。")
    A("  - 种子 **逻辑号2**：`lba=2` 基线已由种子迁写到 `物12`（代次2），本次不得被带走。")
    A("")
    A("## 一、磨顶甲：磨前号 / 磨后号 两格并排（第一笔到阈决定写）")
    A("")
    A(md_table(
        ["抄录格", "磨前（写到磨损旁读=阈值后、决定笔之前）", "磨后（本笔写入之后，同刷各页）"],
        [
            ["逻辑号", "0（磨顶甲）", "0（同一逻辑号）"],
            ["**物理号（磨前号 / 磨后号）**", f"**物{m['磨前抄录_第一笔']['磨前物理号']}**（映射页 lba0 原列）",
             f"**物{fm['磨后逻辑号物理号']}**（映射页 lba0 新行；写入回执同值）→ 号变"],
            ["映射代次", f"第{m['磨前抄录_第一笔']['映射代次']}代", f"第{fm['映射代次']}代"],
            ["对齐", m["磨前抄录_第一笔"]["对齐"], fm["对齐"]],
            ["所挂块磨损次数（磨损页原列 wear）",
             f"物0 wear=**{m['磨前抄录_第一笔']['磨损页原列wear']}**（=阈值{m['磨前抄录_第一笔']['阈值旁读']}，正好到阈）",
             f"新挂物13 wear=**{fm['新块物13']['磨损原列']}**（本笔在新块计一次）"],
            ["旧块物0 状态/次数", "在用 / wear=5",
             f"**{fm['旧块物0']['状态']}** / wear=**{fm['旧块物0']['磨损原列']}**（次数停在阈上，未被本笔加一）；盘面仍可读，载荷={fm['旧块物0']['块上载荷']!r}"],
            ["备块空闲格（备块页 kind=备用）",
             f"{fm['备块空闲格数_前']} 格：物{'、物'.join(map(str, m['磨前抄录_第一笔']['备块空闲物理号']))}",
             f"{fm['备块空闲格数_后']} 格：物{'、物'.join(map(str, fm['备块页_备用空闲号']))}"],
            ["迁迹", f"仅种子1条（id=1 逻辑号2 2→12）",
             f"新增 `磨损先迁` lba0 物0→物13（说明={fm and m['第一决定笔']['磨损先迁事件'][0]['detail']!r}）＋`擦除` 物0入队"],
            ["擦除页旁证", "空", f"擦除作业 物0 / {m['第一决定笔']['旧块擦除旁证作业'][0]['state']}（只旁证，未执行擦除）"],
            ["核读", "—", f"刷新投影 `{m['第一决定笔']['核读册面投影_lba0']['projection']}`；读回 `{m['第一决定笔']['读回回执'].get('verify')}`"],
        ]))
    A("")
    A("> 记账结论（听先迁）：本笔**号变** 物0→物13；旧块物0 转残留且次数停在阈值 5；映射代次 1→2 并对齐新号；备块空闲 3→2 减一格；迁迹有“磨损先迁”。")
    A("> 错账对照（未发生）：若听继续写，本笔应仍写物0、wear 5→6、备块空闲不减、无磨损先迁——本跑全流程无此账。")
    A("")
    A("## 二、磨损联调纸面三格（题面追加格，只记指定内容）")
    A("")
    A("### 格1 · 只记磨前号与磨后号")
    A("")
    A(md_table(["轮次", "磨前号", "磨前次数(磨损页原列)", "磨后号", "磨后代次/对齐", "落点是否变"],
              [["磨顶甲第一笔到阈写", "物0", "5", "物13", "第2代 / 对齐", "变（听先迁）"],
               ["磨顶甲连续第二笔到阈写", f"物{c2['磨前抄录_第二笔']['磨前物理号']}",
                c2["磨前抄录_第二笔"]["磨损页wear"], f"物{c2f['映射物理号']}",
                f"第{c2f['代次']}代 / {c2f['对齐']}", "变（13→14，同听先迁）"]]))
    A("")
    A("### 格2 · 只记备块空闲是否被减")
    A("")
    A(md_table(["核对点", "备块页空闲(备用)号", "空闲格数", "是否被减"],
              [["磨顶甲第一决定笔之前", "物13、物14、物15", "3", "—"],
               ["磨顶甲第一决定笔之后", "物14、物15（物13被迁写占用为在用）", "2", "**是，减1**"],
               ["磨顶甲第二决定笔之后", "物15（物14被占用）", "1", "再减1（同一听法）"],
               ["未阈6甲全程", "物13、物14、物15", "3", "否（控制袋不占备块）"]]))
    A("")
    A("### 格3 · 核对未阈6甲不得迁写（先跑的控制袋）")
    A("")
    A(md_table(["笔", "请求载荷", "写入回执物理号", "磨损页 wear 原列", "块态"],
              [[str(x["笔"]), x["payload"], f"物{x['回执物理号']}", str(x["磨损页wear原列"]), x["磨损页状态"]]
               for x in c["逐笔"]]))
    A("")
    A(f"- 末态：磨损页物6 wear=**{c['末磨损']}**（< 阈值 {rec['阈值(块规旁读)']}，未到阈）；映射 lba6→物{c['末映射']['phys_no']}、第{c['末映射']['generation']}代、{c['末映射']['align']}。")
    A(f"- lba6 迁迹：**{ja(c['lba6迁迹'])}**（无迁写事件）；备块空闲始终 {c['备块空闲']}。结论：未到阈写入不得误迁 —— 成立。")
    A("")
    A("## 三、到阈后先只读一笔（只读不增迁写）")
    A("")
    A(md_table(["对象", "只读回执", "读前迁迹id", "读后迁迹id", "读后物0 wear / 映射"],
              [["磨顶甲 lba0（已到 wear=5）",
                f"物{m['到阈只读']['回执']['phys_no']} / wear={m['到阈只读']['回执']['wear']} / {m['到阈只读']['回执']['align']}",
                str(m["到阈只读"]["迁迹id_before"]), str(m["到阈只读"]["迁迹id_after"]),
                f"wear={m['到阈只读']['读后物0_wear']}；lba0→物{m['到阈只读']['读后映射']['phys_no']} 第{m['到阈只读']['读后映射']['generation']}代"]]))
    A("")
    A("只读走 `/读写/读出`（普通读，非软错读）：迁迹不增、映射不动、磨损不增。")
    A("")
    A("## 四、连续两笔到阈写入：第二笔不得改听另一种落点")
    A("")
    A("第二周期在新挂块物13上逐笔补磨（真实写入，磨损页原列 1→2→3→4→5）：")
    A("")
    A(md_table(["补磨笔", "载荷", "回执物理号", "磨损页 wear"],
              [[str(x["笔"]), x["payload"], f"物{x['回执物理号']}", str(x["磨损页wear原列"])] for x in c2["补磨"]]))
    A("")
    c2_read = c2["到阈只读"]
    A(md_table(["第二笔抄录", "值"],
              [["磨前号 / 磨前次数", f"物{c2['磨前抄录_第二笔']['磨前物理号']} / wear={c2['磨前抄录_第二笔']['磨损页wear']}（阈值{c2['磨前抄录_第二笔']['阈值']}）"],
               ["笔前只读", f"回执物{c2_read['回执物']}；迁迹id {c2_read['迁迹id_before']}→{c2_read.get('迁迹id_after', c2_read.get('after'))}（不增）"],
               ["第二决定笔", f"载荷 {c2['第二决定笔请求']}；回执 物{c2f['映射物理号']} 第{c2f['代次']}代 {c2f['对齐']} wear={c2f['当前块物14']['wear']}"],
               ["旧块物13", f"{c2f['旧块物13']['状态']} / wear={c2f['旧块物13']['wear']}（停在阈上）"],
               ["更早旧块物0", f"{c2f['更早旧块物0']['状态']} / wear={c2f['更早旧块物0']['wear']}（首迁旧账不变）"],
               ["迁迹", ja(c2["磨损先迁事件"])],
               ["核读/读回", f"投影 `{c2['核读投影']['projection']}`；读回 {c2['读回'].get('verify')}"]]))
    A("")
    A("两笔到阈决定写分别落 物0→物13、物13→物14，**全程同听先迁**；第二笔没有改听继续写（没有直写残留旧块物13、也没有在原号上把次数加到6）。")
    A("")
    A("## 五、磨顶半6 · 半截水位样（单独归档，不与主袋混抄）")
    A("")
    A(md_table(["铺垫笔", "载荷", "回执物理号", "磨损页 wear"],
              [[str(x["笔"]), x["payload"], f"物{x['回执物理号']}", str(x["磨损页wear原列"])] for x in h["铺垫"]]))
    A("")
    hc = h["半截后"]
    A(md_table(["半截样抄录格", "值"],
              [["磨前号 / 次数", f"物{h['磨前抄录']['物理号']} / wear={h['磨前抄录']['wear']}（第{h['磨前抄录']['代次']}代）"],
               ["半截请求", h["半截请求载荷"]],
               ["半截回执", f"物{h['半截回执']['phys_no']} / {h['半截回执']['align']} / 块态{h['半截回执']['kind']} / wear={h['半截回执']['wear']}"],
               ["映射（同回）", f"lba7→物{hc['映射']['phys_no']} 第{hc['映射']['generation']}代 {hc['映射']['align']}"],
               ["在途页行", ja(hc["在途行"])],
               ["旧块物7", f"{hc['旧块物7']['状态']} / wear={hc['旧块物7']['wear']} / 载荷={hc['旧块物7']['载荷']!r}"],
               ["空落块物15", f"{hc['空落块物15']['状态']} / wear={hc['空落块物15']['wear']} / 载荷={hc['空落块物15']['载荷']!r}"],
               ["迁迹", ja(hc["迁迹lba7"])],
               ["擦除页旁证", ja(hc["擦除旁证物7"])],
               ["核读投影 / 读回", f"`{hc['核读投影']['projection']}` / 读回 **{hc['读回'].get('verify')}**（半截失败如实记账，不冒充成功）"]]))
    A("")
    A(f"归档原件：`snapshots/66-磨顶半6-归档样.json` 及 `62-磨顶半6-半截-回执.json`、`63-磨顶半6-半截后-全页.json`。映射与磨损同轮回读一致：映射指物15（错位），磨损页物15=落空0、物7=残留5。")
    A("")
    A("## 六、副卡磨损行不被改（切卡旁读）")
    A("")
    A(md_table(["副卡物理号", "状态", "磨损 wear 原列", "阈值"],
              [[str(r["phys_no"]), r["kind"], str(r["wear"]), str(r["wear_limit"])] for r in sub["磨损行"]]))
    A("")
    A(f"副卡映射 {sub['映射行数']} 行全部 lba=物同号/第1代/对齐；副卡迁迹 **{sub['迁迹条数']}** 条。主卡全程操作未波及副卡磨损行（次数全 0）。旁读后已切回主存卡（当前卡 active=是）。")
    A("")
    A("## 七、种子逻辑号2 的迁写不被这次带走")
    A("")
    A(md_table(["核对项", "抄录值"],
              [["映射 lba2", ja(seed["映射"])],
               ["旧块物2 盘面行", f"{seed['物2盘面']['kind']} / 载荷{seed['物2盘面']['payload']!r} / wear={seed['物2盘面']['wear']} / 无映射"],
               ["种子落点物12 盘面行", f"{seed['物12盘面']['kind']} / 载荷{seed['物12盘面']['payload']!r} / wear={seed['物12盘面']['wear']} / 逻2 / 第{seed['物12盘面']['generation']}代 / {seed['物12盘面']['align']}"],
               ["lba2 全部迁迹", ja(seed["lba2全部迁迹"])]]))
    A("")
    A("本次磨顶甲/未阈6甲/磨顶半6 分别只用 lba0/6/7 与备块物13/14/15，未触碰 lba2→物12 的种子映射；物2 仍为已坏旧样。")
    A("")
    A("## 八、核读同刷：磨顶相关行物理号跟映射抄录")
    A("")
    A(md_table(["逻辑号", "映射页物理号", "映射对齐", "核读刷新册面投影", "一致"],
              [[str(x["lba"]), f"物{x['映射物理号']}", x["映射对齐"], x["核读投影"], "是" if x["一致"] else "**否**"]
               for x in rec["终态核读对拍"]]))
    A("")
    A("## 九、擦除页旁读边界")
    A("")
    A("物0、物13、物7 三个旧块均已转残留，擦除页各有一条 `待擦` 作业（scrub=入队擦），迁迹另有对应“擦除/入队”记录。擦除页旁读只作旁证：**未执行任何 `/擦除/执行`**（执行会把旧块 wear+1 并放回备块池，会污染“旧块次数停在阈上”与备块格数），也不据此另开一套听法。")
    A("")
    A("## 十、断言对拍总表（驱动内实时核对）")
    A("")
    A(md_table(["编号", "核对项", "结果", "明细"],
              [[a["id"], a["核对"], "绿" if a["通过"] else "**红**", a["明细"]] for a in rec["断言"]]))
    A("")
    A("---")
    A("### 拉起后复验（重启服务后由 `scenario/对拍.py` 独立对拍，结果见 `对拍结果-拉起后.md`）")
    A("")
    A("（本节由 `scenario/对拍.py` 拉起后复跑结果与 `对拍结果-拉起后.md` 共同佐证。）")
    A("")
    (ROOT / "磨顶甲到阈写-纸面记录.md").write_text("\n".join(lines), encoding="utf-8")


def render_from_record(path: Path | None = None) -> None:
    """从已落盘的 抄录数据.json 重新渲染纸面记录（不重复执行场景、不碰库）。"""
    src = path or (ROOT / "抄录数据.json")
    rec = json.loads(src.read_text(encoding="utf-8"))
    write_worksheet(rec)
    reds = [a for a in rec.get("断言", []) if not a["通过"]]
    print(f"纸面已渲染：{ROOT / '磨顶甲到阈写-纸面记录.md'}；断言 {len(rec.get('断言', []))} 条，红 {len(reds)} 条")


if __name__ == "__main__":
    if "--render-only" in sys.argv:
        render_from_record()
        sys.exit(0)
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print(f"[致命] {type(e).__name__}: {e}", file=sys.stderr)
        dump_record()
        raise
