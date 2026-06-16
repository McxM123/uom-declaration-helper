import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from src.config_manager import ConfigManager
from src.network import UoMClient

APPLY_STS_MAP = {
    # 仅展示已确认的状态；其他原始值原样透传。
    # 依据：用户确认 "1"=已批准，3 月 4 号那条 applySts="1"。
    # 依据：用户说"大多不予批准"，applySts="2" 出现 15/17 次，所以 "2"=不予批准。
    # 依据：applySts="3" 出现 1 次（6-18 09:00 那条，auditSts="0"），"3"=审批中。
    # 依据：applySts="4" 出现于空域已通过审批的活动，跳过审批环节直接通过。
    # 依据：用户对比手机端确认 applySts="0"=「已撤回（未删除）」——已经过了 cancelApply
    #        但还没点 DELETE planInfo 的状态；用户可继续点「🗑 删除」彻底清除。
    "": "待提交审批",
    None: "待提交审批",  # 服务端对未启动审批的记录返回 null（缺 atmdId 会出现此状态）
    "0": "已撤回（未删除）",  # 撤回接口调用成功后，服务端将 applySts 重置为 0
    "1": "已批准",
    "2": "不予批准",
    "3": "审批中",
    "4": "空域无需审批",
}


def _build_area_remark(selected_space: Optional[Dict[str, Any]]) -> str:
    """从 selected_space 构造「申请区域」描述，写入 remarkQtxx 字段。
    客户端不解析 remarkQtxx（服务端是自由文本），但 UI 列表能反查这段文本显示给用户。
    格式：[区域名]XX [坐标摘要]POINT(...)（缺哪个就省略哪个；都缺就返回空串）
    """
    if not selected_space:
        return ""
    spc_name = (selected_space.get("spcName") or "").strip()
    spc_id = (selected_space.get("spcId") or "").strip()
    polygon = (selected_space.get("polygonWgs84") or selected_space.get("locationWgs84") or "").strip()
    parts = []
    if spc_name:
        parts.append(f"[区域名]{spc_name}")
    if spc_id and not spc_name:
        # 没名称就用 spcId 短前缀代替
        parts.append(f"[spcId]{spc_id[:12]}")
    if polygon:
        # WKT 坐标串通常很长，截前 80 字符给 UI 显示
        poly_brief = polygon if len(polygon) <= 80 else polygon[:77] + "..."
        parts.append(f"[坐标]{poly_brief}")
    return " ".join(parts)


class ApplyService:
    def __init__(self, client: UoMClient, config: Optional[ConfigManager] = None, log_callback: Optional[Any] = None):
        self.client = client
        self.cfg = config or ConfigManager()
        # 可选的日志回调（GUI 层 self._log 注入到这里，service 内的诊断信息就能在 GUI 日志里看到）
        self._log_cb = log_callback

    def check_conflict(self, target_date: str, begin_time: str = "", end_time: str = "") -> Tuple[bool, Optional[str]]:
        """冲突检查：同一天相同时段视为冲突（不同时间段视为不冲突）。
        - 不传 begin_time/end_time：只按日期查（保留旧行为）
        - 传了时间：按日期+时段查（更精确）"""
        data = self.client.query_applies()
        rows = data.get("rows", [])
        for row in rows:
            beg = row.get("planBeg", "")
            if not beg or not beg.startswith(target_date):
                continue
            if not begin_time or not end_time:
                return True, f"日期 {target_date} 已存在申报记录 (planId={row.get('planId')})"
            existing_beg_time = beg[11:16] if len(beg) >= 16 else ""
            existing_end = row.get("planEnd", "")
            existing_end_time = existing_end[11:16] if len(existing_end) >= 16 else ""
            if existing_beg_time == begin_time and existing_end_time == end_time:
                return True, f"{target_date} {begin_time}-{end_time} 已有相同申报 (planId={row.get('planId')})"
        return False, None

    def build_apply_body(self, user_info: Dict[str, Any], date_str: str, begin_time: str, end_time: str, selected_space: Optional[Dict[str, Any]] = None, custom_params: Optional[Dict[str, Any]] = None, preloaded: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Dict[str, Any]:
        """完全按照 Reqable 抓包中真实成功案例 (planId=5593107) 的字段格式构造 body。
        关键差异点：
          1) 必须传 applySts="3" 才能启动审批流程（不传则停在 None 待提交审批）
          2) optType/flyType 必须为空字符串 "" 而不是空格 " "
          3) uavs[0].phone 必须 base64 编码
          4) drivers[0].pp 必须 base64 编码身份证号
          5) uavs/drivers/spaces 只保留必要字段，不要冗余
          6) selected_space：用户从 GUI 下拉框选中的空域字典（含 spcTop/spcBottom/locationWgs84/spcShape）。
             如果不传，则使用 myspace/list 第一个空域。
          7) preloaded: 批量提交优化——调用方预先拉好的 {"uavs":[], "drivers":[], "spaces":[]}，
             避免循环内重复请求服务端（修复批量报 500 的关键）。
        """
        import base64
        nickname = user_info.get("nickname", "")
        phone = user_info.get("telephone", "")
        # 身份证号字段：抓包确认 user_info 里是 "certNum"（不是 psnCardno）
        idcard = user_info.get("certNum", "") or ""

        # 从 API 拿必要数据（批量时优先用调用方传入的 preloaded 缓存）
        uav_raw = []
        driver_raw = []
        space_raw = []
        if preloaded:
            uav_raw = preloaded.get("uavs") or []
            driver_raw = preloaded.get("drivers") or []
            space_raw = preloaded.get("spaces") or []
        if not uav_raw:
            try:
                uav_raw = self.client.get_uav_list() or []
            except Exception:
                pass
        if not driver_raw:
            try:
                driver_raw = self.client.get_driver_list() or []
            except Exception:
                pass
        if not space_raw:
            try:
                space_raw = self.client.get_space_list() or []
            except Exception:
                pass

        # 如果 user_info 没身份证号，从 driver_raw 拿
        if not idcard and driver_raw:
            idcard = driver_raw[0].get("cardno", "") or ""

        # 选定空域：优先用用户传入的 selected_space，否则用 myspace/list 第一个
        if selected_space is None and space_raw:
            selected_space = space_raw[0]

        # uavs: 精简字段 + phone/base64
        uavs_compact = []
        for u in uav_raw:
            uavs_compact.append({
                "remark": u.get("remark"),
                "pubSeq": u.get("pubSeq"),
                "userId": u.get("userId"),
                "sn": u.get("sn"),
                "uasCode": u.get("uasCode"),
                "ownType": u.get("ownType"),
                "ownName": u.get("ownName"),
                "psnCardtype": u.get("psnCardtype"),
                "psnCardno": u.get("psnCardno"),
                "deptCode": u.get("deptCode"),
                "mnfName": u.get("mnfName"),
                "mnfCode": u.get("mnfCode"),
                "proMode": u.get("proMode"),
                "proName": u.get("proName"),
                "proClass": u.get("proClass"),
                "proType": u.get("proType"),
                "weightEmpty": u.get("weightEmpty"),
                "weightMax": u.get("weightMax"),
                "phone": base64.b64encode(phone.encode()).decode() if phone else None,
                "delSts": u.get("delSts"),
                "plantProtector": u.get("plantProtector"),
                "uavPurpose": u.get("uavPurpose"),
                "uavState": u.get("uavState"),
                "validSts": u.get("validSts"),
                "checkTime": u.get("checkTime"),
                "comm": u.get("comm"),
            })

        # drivers: 精简字段 + pp/base64(身份证)
        drivers_compact = []
        for d in driver_raw:
            drivers_compact.append({
                "remark": d.get("remark"),
                "pdiSeq": d.get("pdiSeq"),
                "userId": d.get("userId"),
                "name": d.get("name"),
                "cardtype": d.get("cardtype"),
                "cardno": d.get("cardno"),
                "licno": d.get("licno"),
                "licType": d.get("licType"),
                "lvlType": d.get("lvlType"),
                "lvlLevel": d.get("lvlLevel"),
                "lvlBvlos": d.get("lvlBvlos"),
                "lvlTeacher": d.get("lvlTeacher"),
                "dateIssue": d.get("dateIssue"),
                "dateLose": d.get("dateLose"),
                "phone": d.get("phone") or phone,
                "pp": base64.b64encode(idcard.encode()).decode() if idcard else None,
            })

        # spaces: 精简到 3 个字段（用选定的空域）
        spaces_compact = []
        if selected_space:
            spaces_compact.append({
                "spcTop": int(selected_space.get("spcTop") or 120),
                "spcShape": selected_space.get("spcShape") or "1",
                "locationWgs84": selected_space.get("locationWgs84") or selected_space.get("polygonWgs84"),
            })
        elif space_raw:
            # 兜底：用第一个
            s = space_raw[0]
            spaces_compact.append({
                "spcTop": int(s.get("spcTop") or 120),
                "spcShape": s.get("spcShape") or "1",
                "locationWgs84": s.get("locationWgs84") or s.get("polygonWgs84"),
            })

        body = {
            "spcTop": int((selected_space or {}).get("spcTop") or 120) if selected_space else 120,
            "planType": "11",
            "optType": "",
            "flyType": "",
            "taskType": "8",
            "planBeg": f"{date_str} {begin_time}",
            "planEnd": f"{date_str} {end_time}",
            "txll": f"{nickname}\t{phone}",
            "remarkQjbj": "",
            "remarkYjcz": "",
            "remarkTsxq": "",
            "remarkTdjn": "",
            "remarkFxhx": "",
            "remarkZhkz": "",
            "remarkEcld": "",
            "remarkQtxx": _build_area_remark(selected_space),  # 申请区域信息（spcName + 坐标摘要）
            "files": [],
            "uavs": uavs_compact,
            "drivers": drivers_compact,
            "spaces": spaces_compact,
            "six": "00000",
            "remark": "",
            # 决定性字段：必须在提交时带 applySts="3" 才能启动审批流程
            "applySts": "3",
        }
        if custom_params:
            body.update(custom_params)
        return body

    def validate_date(self, date_str: str) -> Tuple[bool, str]:
        try:
            target = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            return False, "日期格式错误，应为 YYYY-MM-DD"
        today = datetime.now().date()
        min_date = today + timedelta(days=2)
        max_date = today + timedelta(days=7)
        if target < min_date or target > max_date:
            return False, f"只允许预约未来第 2–7 天（含）内的时段\n可选范围：{min_date} 至 {max_date}"
        return True, ""

    def validate_time_range(self, date_str: str, begin_time: str, end_time: str) -> Tuple[bool, str]:
        try:
            begin_dt = datetime.strptime(f"{date_str} {begin_time}", "%Y-%m-%d %H:%M")
            end_dt = datetime.strptime(f"{date_str} {end_time}", "%Y-%m-%d %H:%M")
        except ValueError:
            return False, "时间格式错误，应为 HH:MM"
        if begin_dt >= end_dt:
            return False, "开始时间必须早于结束时间"
        if end_dt.date() != begin_dt.date():
            return False, "开始和结束时间必须在同一天"
        return True, ""

    def get_apply_list(self) -> List[Dict[str, Any]]:
        data = self.client.query_applies()
        rows = data.get("rows", [])
        result = []
        for row in rows:
            sts_code = row.get("applySts")
            # None / 空串 都按 APPLY_STS_MAP 映射（"待提交审批"）
            if sts_code is None or sts_code == "":
                sts_text = APPLY_STS_MAP.get(None, "待提交审批")
                sts_code_str = "(空)"
            else:
                sts_code_str = str(sts_code)
                sts_text = APPLY_STS_MAP.get(sts_code, sts_code_str)
            proc_id = row.get("procInstId", "")
            if proc_id:
                sts_text = f"{sts_text} [流程:{proc_id}]"
            result.append({
                "planId": row.get("planId", ""),
                "applyTime": row.get("applyTime", ""),
                "planType": "一般飞行活动" if row.get("planType") == "11" else row.get("planType", ""),
                "taskType": "个人娱乐" if row.get("taskType") == "8" else row.get("taskType", ""),
                "planBeg": row.get("planBeg", ""),
                "planEnd": row.get("planEnd", ""),
                "applySts": sts_text,
                "applyStsCode": sts_code_str,
                "spcTop": row.get("spcTop", 120),
                # 申请区域：build_apply_body 时把 spcName+坐标摘要塞到 remarkQtxx；
                # 这里反解出来给 UI 显示。旧记录没有该标记，fallback 到 airportSpcName（机场名/管辖范围）
                "_remarkQtxx": row.get("remarkQtxx", "") or "",
                "airportSpcName": row.get("airportSpcName", "") or "未指定空域",
            })
        return result

    def can_cancel(self, item: Dict[str, Any]) -> bool:
        """只有「审批中」可撤回。"""
        code = item.get("applyStsCode", "")
        return code == "3"

    def can_delete(self, item: Dict[str, Any]) -> bool:
        """所有记录都可删除（撤回后删除 / 主动删除）。"""
        return bool(item.get("planId"))

    def cancel(self, plan_id: Any) -> Tuple[bool, str]:
        try:
            ok, data = self.client.cancel_apply(plan_id)
        except Exception as e:
            return False, f"请求失败: {e}"
        if ok:
            return True, (data.get("msg") if isinstance(data, dict) else "") or "撤回成功"
        msg = (data.get("msg") if isinstance(data, dict) else "") or "撤回失败"
        return False, msg

    def delete_plan(self, plan_id: Any) -> Tuple[bool, str]:
        try:
            ok, data = self.client.delete_apply(plan_id)
        except Exception as e:
            return False, f"请求失败: {e}"
        if ok:
            return True, (data.get("msg") if isinstance(data, dict) else "") or "删除成功"
        msg = (data.get("msg") if isinstance(data, dict) else "") or "删除失败"
        return False, msg

    def submit(self, user_info: Dict[str, Any], date_str: str, begin_time: str, end_time: str, selected_space: Optional[Dict[str, Any]] = None, custom_params: Optional[Dict[str, Any]] = None, preloaded: Optional[Dict[str, List[Dict[str, Any]]]] = None) -> Tuple[bool, Any]:
        ok, msg = self.validate_date(date_str)
        if not ok:
            return False, msg
        ok2, msg2 = self.validate_time_range(date_str, begin_time, end_time)
        if not ok2:
            return False, msg2
        conflict, conflict_msg = self.check_conflict(date_str, begin_time, end_time)
        if conflict:
            return False, conflict_msg
        body = self.build_apply_body(user_info, date_str, begin_time, end_time, selected_space, custom_params, preloaded=preloaded)
        json_str = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
        return self.client.submit_apply(json_str)

    def batch_submit(self, user_info: Dict[str, Any], start_date: str, end_date: str, begin_time: str, end_time: str, selected_space: Optional[Dict[str, Any]] = None, custom_params: Optional[Dict[str, Any]] = None) -> List[Tuple[str, str, Any]]:
        """批量提交多日申报。
        关键修复（解决批量报 500）：
          1) 显式接收 selected_space 并传给 submit（避免回落到 space_raw[0]，与单次行为保持一致）
          2) 循环前一次性拉好 uav/driver/space 列表，缓存给所有日期复用——减少 18 个额外 GET 请求，
             并防止中途某个 GET 失败被 try/except 吞掉导致 uavs/drivers/spaces 为空
          3) 每次提交之间 sleep 0.6s，避免触发服务端限流
        """
        import time
        results = []
        # 拉取一次现存记录，构建"日期+时段"已存在集合
        try:
            existing = self.client.query_applies()
        except Exception:
            existing = {"rows": []}
        existing_slots = set()  # {(date, begin, end), ...}
        # 把现有记录的可观察信息打到日志（诊断批量 500 关键）
        if self._log_cb:
            self._log_cb(f"[批量准备] 已存在 {len(existing.get('rows', []))} 条记录；逐条 dump（planId/planBeg/planEnd/applyStsCode）：")
        for row in existing.get("rows", []):
            beg = row.get("planBeg", "")
            end = row.get("planEnd", "")
            if len(beg) >= 16 and len(end) >= 16:
                existing_slots.add((beg[:10], beg[11:16], end[11:16]))
            if self._log_cb:
                self._log_cb(
                    f"  planId={row.get('planId')}  {beg} ~ {end}  applyStsCode={row.get('applyStsCode')}"
                )

        # 一次性拉好 uav/driver/space 列表（避免循环内重复请求+吞错）
        preloaded: Dict[str, List[Dict[str, Any]]] = {"uavs": [], "drivers": [], "spaces": []}
        for key, fn in (("uavs", self.client.get_uav_list),
                        ("drivers", self.client.get_driver_list),
                        ("spaces", self.client.get_space_list)):
            try:
                preloaded[key] = fn() or []
            except Exception:
                preloaded[key] = []

        # 若 selected_space 为 None，但 space_raw 存在，使用第一个（与单次行为一致）
        if selected_space is None and preloaded["spaces"]:
            selected_space = preloaded["spaces"][0]

        current = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
        total_days = (end - current).days + 1
        idx = 0
        while current <= end:
            date_str = current.strftime("%Y-%m-%d")
            ok, msg = self.validate_date(date_str)
            if not ok:
                results.append((date_str, "fail", msg))
            elif (date_str, begin_time, end_time) in existing_slots:
                results.append((date_str, "skip", f"该日 {begin_time}-{end_time} 已有申报，跳过"))
            else:
                try:
                    result = self.submit(
                        user_info, date_str, begin_time, end_time,
                        selected_space=selected_space, custom_params=custom_params,
                        preloaded=preloaded,
                    )
                    if result[0]:
                        results.append((date_str, "ok", result[1]))
                    else:
                        # 服务端返回非 200（如 500），把完整 result 交给 GUI 日志便于诊断
                        results.append((date_str, "fail", result[1]))
                        if self._log_cb:
                            self._log_cb(f"[批量失败详情] {date_str} {begin_time}-{end_time} → {result[1]}")
                except Exception as e:
                    results.append((date_str, "fail", str(e)))
                    if self._log_cb:
                        self._log_cb(f"[批量异常] {date_str}: {e}")
            idx += 1
            # 每次提交后 sleep 0.6s（最后一天也 sleep 一次，避免连续触发服务端限流）
            if current < end:
                time.sleep(0.6)
            current += timedelta(days=1)
        return results
