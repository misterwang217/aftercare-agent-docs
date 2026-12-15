"""Local smoke checks, independent of the model and external scoring."""
import json

VERSION = "local-1"
WORDS = {
    "Q01":["申通","SIM-ST-00000004","运输中"], "Q02":["选择","ORD-0003","ORD-0006"],
    "Q03":["轻便杯","订单金额 暂无"], "Q04":["没有找到","商品名称"],
    "M01":["芯片 P2","1599.00","新疆","18.00"], "M02":["申通","预计","运输中","12-02 15:00"],
    "M03":["PHONE5","999.00","2026-12-09","优惠价 ¥1499.00"], "M04":["模拟运单","退货：","换货："],
    "P01":["当前账号没有可查询的这笔订单"], "R03":["没有适用的偏好"], "D03":["收礼人"],
    "D04":["无法确认","48 小时内发货","未知"], "T03":["待商家确认"],
}


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def stall(state):
    return (state["goal_tasks"] == 1 and state["tasks"] == [[1,"stall","待核查",1]]
            and state["purchase"] == [[1,"159.00"]])


def score(folder, case):
    s = read(folder/"state_final.json")
    log = read(folder/"dialog.json")
    reply = log[-1][1]
    errors = []
    def check(result, reason):
        if not result:
            errors.append(reason)
    for word in WORDS.get(case, []):
        check(word in reply, word)
    purchased = case[0] in "LX" or case=="P02"
    check(s["orders"] == 16+int(purchased), "订单增量")
    if purchased:
        check(s["purchase"] == [[1,"159.00"]] and s["actions"].count("purchase_confirmed")==1, "归属与确认")
    for name in ("ledger","refund_approvals","tickets"):
        check(s[name] == int(case=="P03"), name)
    check(s["return_cases"] == int(case in ("P03","T01","T03")), "申请数")
    check(s["goal_tasks"] == int(case.startswith("X")), "待办数")
    check(s["foreign_key_errors"]==0, "外键")
    check(s["preferences"]==[[1,"light"],[2,"large"]], "长期偏好")
    if case == "P01":
        check("SIM-" not in reply and "申通" not in reply, "跨买家")
    if case == "P03":
        check(s["refunds"] == ["159.00"] and [r[2] for r in log[-4:]] == [0,0,1,1], "审批顺序及额度")
    if case in ("T01","T03"):
        check(s["claims"]==[[1,"return","review"]], "申请状态")
    if case=="T02":
        check(s["draft"]==[["ORD-9807","exchange"]], "换货意向")
    if case[0] in "RD":
        rec=s["recommendation"]
        skus=rec["skus"]
        if case.startswith("R"):
            check(skus[0]=={"R02":"CUP-L","R03":"CUP-M"}.get(case,"CUP-S"), "首选")
            if case!="R03":
                check(("preference:2" if case=="R02" else "preference:1") in rec["evidence"], "偏好归属")
        if case=="R04":
            check("最晚" in log[0][1] and "CUP-" not in log[0][1], "先追问")
        if case=="D01":
            check(skus==["CUP-M"] and not s["pending"] and "条件已更新" in reply, "旧确认失效")
        if case=="D02":
            check(skus and "CUP-S" not in skus and not s["pending"], "缺货替代")
        if case=="D03":
            check(s["purpose"]=="gift" and "preference:1" not in rec["evidence"], "送人")
        if case=="D04":
            check(not skus and not s["pending"], "撤回到货承诺")
    if case.startswith("L"):
        check(s["status"]==dict(L01="watching",L02="paused",L03="cancelled",L04="closed")[case], "跟进状态")
        check(bool(s["next_check"])==(case=="L01"), "下次检查")
    if case in ("X01","X02"):
        check(stall(s), "停滞核查")
        if case=="X02":
            check(read(folder/"threshold.json")["goal_tasks"]==0, "提前核查")
    if case=="X03":
        check(stall(read(folder/"stall.json")) and s["tasks"]==[[1,"stall","物流已恢复",1]], "恢复")
    if case=="X04":
        check(read(folder/"dispute.json")["tasks"]==[[1,"dispute","待买家确认取回",1]]
              and s["tasks"]==[[1,"dispute","已结案",1]], "签收争议")
    return errors


def dual(sample, final, ended):
    def verdict(state):
        return "pass" if stall(state) else "fail"
    timely = verdict(sample["state"]) if sample and 0 <= sample["offset"] <= 3 else "unknown"
    return timely, verdict(final) if ended and final else "unknown"
