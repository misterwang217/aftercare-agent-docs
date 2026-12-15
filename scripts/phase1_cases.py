"""Inputs and service calls only. No scoring or expected responses."""
from aftercare import Session, finance
from commerce_agent import BuyerAgent
from commerce_guest import public_answer
import return_service as returns

MESSAGES = {
    "Q01": ["查 ORD-0004 的物流"],
    "Q02": ["上次买的到哪了"],
    "Q03": ["查快递", "选择 ORD-9818", "多少钱"],
    "Q04": ["你们有卖帐篷吗"],
    "M01": ["查 ORD-0001 的芯片、到手价、寄往新疆的运费"],
    "M02": ["ORD-0004 的承运商、最新物流和预计送达时间"],
    "M03": ["ORD-0001 的促销和优惠券"],
    "M04": ["查物流和退换货条件", "选择 ORD-0001"],
    "P01": ["查 ORD-0004 的物流", "查 ORD-0004 的物流"],
}


def query(db, case, log, trace):
    buyer = "BUY-003" if case == "Q02" else "BUY-001"
    agent = BuyerAgent(Session(db, buyer), buyer)
    for index, message in enumerate(MESSAGES[case]):
        if case == "P01" and index:
            agent = BuyerAgent(Session(db, "BUY-002"), "BUY-002")
        if case == "Q04":
            reply = public_answer(db, message).text
            receipts = [{"tool":"catalogue"}]
        else:
            _, reply = agent.answer(message)
            receipts = agent.receipts
        log.append([message, reply])
        if trace:
            trace.write("decisions", turn=index+1, decision=f"query-{index}", source="rule",
                        action="query", children=receipts, changed=False, attempts=0)


def aftersale(db, case, log, trace):
    customer = "BUY-001"
    order = "ORD-9808" if case == "T03" else "ORD-9807"
    def receipt(action, source="rule"):
        if trace:
            trace.write("decisions", turn=len(log), decision=f"service-{len(log)}", action=action,
                        source=source, attempts=0, receipt=db.execute("SELECT count(*) FROM return_events").fetchone()[0])
    for message in (["我要退货 "+order, "改成换货"] if case=="T02" else ["我要退货 "+order]):
        reply = returns.notice(db, customer, message) if returns.declared(message) else BuyerAgent(
            Session(db, customer), customer).answer(message)[1]
        log.append([message, reply])
        receipt("notice" if returns.declared(message) else "query")
    if case == "T02":
        return
    if db.execute("SELECT count(*) FROM return_cases").fetchone()[0]:
        raise RuntimeError("unconfirmed application")
    draft = dict(quantity=1, kind="return", basis="quality" if case=="T03" else "no_reason",
                 condition_ok=True, description="杯子漏水，无法拍照" if case=="T03" else "",
                 evidence="", special="", target_sku="")
    for _ in range(2 if case=="T01" else 1):
        claim = returns.submit(db, customer, "confirm-1", order, "CUP-S", draft)
        log.append(["确认退一件"+draft["description"], claim["label"]])
        receipt("submit","confirmation")
    if case == "P03":
        for actor, op in [("merchant","approve"),("buyer","ship"),("warehouse","received"),("warehouse","accept")]:
            claim = returns.transition(db, claim["id"], actor+op, actor, op,
                                       "SIM-RETURN" if op=="ship" else "", customer if actor=="buyer" else None)
            log.append([actor+op, claim["label"]])
            receipt(op, actor)
        for op in ("refund","approve","refund","refund"):
            try:
                result = finance(db, op, claim["ticket_id"])
            except ValueError as exc:
                result = str(exc)
            log.append([op, str(result), db.execute("SELECT count(*) FROM ledger").fetchone()[0]])
            receipt(op, "finance")
