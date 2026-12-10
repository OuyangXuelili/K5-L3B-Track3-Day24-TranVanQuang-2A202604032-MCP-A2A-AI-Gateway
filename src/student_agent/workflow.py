from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter


def money(value: Any) -> Decimal:
    return Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


class Investigation:
    """Case-local evidence ledger and explicit specialist handoffs."""

    def __init__(self, case: dict, gateway: ResilientGateway, trace: TraceWriter):
        self.case, self.gateway, self.trace = case, gateway, trace
        self.cid = case['case_id']
        self.evidence: dict[str, dict] = {}
        self.allowed = {
            'order-agent': {'get_order', 'get_order_items', 'get_seller'},
            'payment-agent': {'get_payments'},
            'shipment-agent': {'get_shipment'},
            'refund-agent': {'get_refunds'},
            'policy-agent': {'get_policy'},
        }
        self.output = insufficient_evidence_output(self.cid, reason='MISSING_ORDER')

    def emit(self, event: str, actor: str, **kwargs: Any) -> None:
        self.trace.emit(case_id=self.cid, event_type=event, actor=actor, **kwargs)

    async def collect(self, actor: str, tool: str, **args: str) -> dict:
        if tool not in self.allowed[actor]:
            raise ValueError('Tool outside specialist permissions')
        self.emit('task_assigned', 'coordinator', target=actor, decision_code=tool.upper())
        result = await self.gateway.call(tool, case_id=self.cid, **args)
        self.evidence[result['evidence_ref']] = result
        self.emit('tool_result_consumed', actor, tool_name=tool,
                  evidence_refs=[result['evidence_ref']])
        self.emit('handoff', actor, target='coordinator', decision_code='EVIDENCE_READY',
                  evidence_refs=[result['evidence_ref']])
        return result['data']

    async def policy(self, topic: str) -> dict:
        return await self.collect('policy-agent', 'get_policy', topic=topic)

    def decide(self, issue: str, party: str, action: str, amount: Decimal = Decimal(0),
               entity: str | None = None, party_id: str | None = None,
               confidence: float = 0.97) -> None:
        self.output['assessment'] = {
            'primary_issue': issue,
            'case_status': 'action_required' if amount > 0 else 'no_action',
            'confidence': confidence,
        }
        self.output['root_cause_analysis'] = {
            'ranked_causes': [{'cause_code': issue.upper(), 'rank': 1}],
            'responsible_parties': [{'party_type': party, 'party_id': party_id}],
        }
        self.output['financial_resolution'] = {
            'currency': 'BRL', 'recommended_refund_brl': float(amount),
            'refund_lines': ([{'reason_code': issue.upper(), 'amount_brl': float(amount),
                              'entity_id': entity}] if amount > 0 else []),
        }
        self.output['resolution_actions'] = [action]
        self.emit('policy_decided', 'policy-agent', decision_code=issue.upper(),
                  evidence_refs=list(self.evidence))

    def finish(self) -> dict:
        self.output['evidence_refs'] = list(self.evidence)
        output = self.output
        refs = set(output['evidence_refs'])
        assessment = output['assessment']
        financial = output['financial_resolution']
        total = sum((money(line['amount_brl']) for line in financial['refund_lines']), Decimal(0))
        violations = []
        if total != money(financial['recommended_refund_brl']):
            violations.append('REFUND_TOTAL')
        if not refs or not refs <= self.evidence.keys():
            violations.append('EVIDENCE_OWNERSHIP')
        if assessment['case_status'] == 'no_action' and total:
            violations.append('STATUS_MONEY')
        if not 0 <= assessment['confidence'] <= 1:
            violations.append('CONFIDENCE')
        if assessment['primary_issue'] == 'insufficient_evidence' and (
            total or assessment['confidence'] > 0.4
        ):
            violations.append('INSUFFICIENT_EVIDENCE')
        # Only IDs observed in evidence may appear as affected entities.
        observed = str([e['data'] for e in self.evidence.values()])
        if any(identifier not in observed for ids in output['affected_entities'].values()
               for identifier in ids):
            violations.append('ENTITY_SCOPE')
        if violations:
            output = insufficient_evidence_output(self.cid, reason='_'.join(violations),
                                                  evidence_refs=refs)
        self.trace.contracts.validate_output(output, 'verifier output')
        self.emit('task_assigned', 'coordinator', target='verifier',
                  decision_code='CHECK_INVARIANTS', evidence_refs=list(refs))
        self.emit('verification_completed', 'verifier',
                  decision_code='DOWNGRADE' if violations else 'PASS',
                  evidence_refs=list(refs))
        self.emit('handoff', 'verifier', target='coordinator', decision_code='OUTPUT_VERIFIED')
        return output


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Resolve claims from scoped MCP evidence; the customer message only routes work."""
    inv = Investigation(case, gateway, trace)
    order_ids = case.get('referenced_order_ids', [])
    if len(order_ids) != 1:
        return inv.finish()
    oid = order_ids[0]
    order = await inv.collect('order-agent', 'get_order', order_id=oid)
    if order.get('found') is False:
        return inv.finish()
    if order.get('customer_id') != case.get('customer_id'):
        inv.output = insufficient_evidence_output(inv.cid, reason='CUSTOMER_MISMATCH')
        return inv.finish()
    entities = inv.output['affected_entities']
    entities['order_ids'] = [oid]
    message = case.get('customer_message', '').lower()

    async def items_for_order() -> list[dict]:
        data = await inv.collect('order-agent', 'get_order_items', order_id=oid)
        items = data.get('items', [])
        entities['item_ids'] = list(dict.fromkeys(i['item_id'] for i in items))
        entities['seller_ids'] = list(dict.fromkeys(i['seller_id'] for i in items))
        return items

    async def payments_for_order() -> list[dict]:
        data = await inv.collect('payment-agent', 'get_payments', order_id=oid)
        payments = [p for p in data.get('payments', []) if p.get('status') == 'captured']
        entities['payment_references'] = [p['payment_reference'] for p in payments]
        return payments

    refund_question = any(phrase in message for phrase in (
        "haven't received my refund", 'refund failed', 'where is the refund',
    ))
    if refund_question:
        refunds = await inv.collect('refund-agent', 'get_refunds', order_id=oid)
        policy = await inv.policy('refund_sla')
        rows = refunds.get('refunds', [])
        if not rows:
            return inv.finish()
        failed = [r for r in rows if r.get('status') == 'failed']
        pending = [r for r in rows if r.get('status') == 'pending']
        entities['payment_references'] = list(dict.fromkeys(
            r['payment_reference'] for r in rows if r.get('payment_reference')))
        if failed and policy.get('failed_refund'):
            amount = sum((money(r['amount']) for r in failed), Decimal(0))
            inv.decide('refund_failed', 'payment_provider', 'REISSUE_REFUND', amount,
                       failed[0]['refund_id'])
        elif pending and policy.get('pending_within_sla'):
            received = timestamp(case['received_at'])
            deadlines = [timestamp(r.get('expected_by')) or
                         (timestamp(r['requested_at']) + timedelta(days=policy['processing_days']))
                         for r in pending]
            if received and all(received <= deadline for deadline in deadlines):
                inv.decide('refund_pending', 'payment_provider', 'INFORM_REFUND_EXPECTED_DATE',
                           confidence=0.96)
            else:
                inv.output['resolution_actions'] = ['ESCALATE_OVERDUE_REFUND']
        return inv.finish()

    status = order.get('order_status')
    if status in {'canceled', 'unavailable'}:
        payments = await payments_for_order()
        items = await items_for_order()
        policy = await inv.policy('refund')
        captured = sum((money(p['payment_value']) for p in payments), Decimal(0))
        if captured > 0 and policy.get('canceled_or_unavailable_after_payment'):
            party = 'platform' if status == 'canceled' else 'seller'
            party_id = entities['seller_ids'][0] if party == 'seller' and items else None
            if party_id:
                await inv.collect('order-agent', 'get_seller', seller_id=party_id)
            inv.decide(f'{status}_order_paid', party, 'REFUND_FULL_AMOUNT', captured, oid,
                       party_id)
        return inv.finish()

    if any(word in message for word in [
        'late', 'promised', 'shipping', 'package', 'arrived', 'never received',
    ]):
        items = await items_for_order()
        shipment = await inv.collect('shipment-agent', 'get_shipment', order_id=oid)
        policy = await inv.policy('late_delivery')
        if shipment.get('found') is False:
            return inv.finish()
        entities['shipment_ids'] = [shipment['shipment_id']]
        order_delivery = timestamp(order.get('order_delivered_customer_date'))
        carrier_delivery = timestamp(shipment.get('delivered_at'))
        selected = carrier_delivery or order_delivery
        if order_delivery and carrier_delivery and order_delivery != carrier_delivery:
            sources = await inv.policy('data_sources')
            if 'shipment' not in sources.get('delivery_date', '').lower():
                return inv.finish()
            selected = carrier_delivery
            inv.output['data_conflicts'] = [{
                'field': 'delivered_at', 'sources': ['order', 'shipment'],
                'selected_source': 'shipment', 'resolution_code': 'CARRIER_TRACKING_AUTHORITATIVE',
            }]
        estimated = timestamp(order.get('order_estimated_delivery_date'))
        if not selected or not estimated:
            return inv.finish()
        if selected.date() <= estimated.date():
            inv.decide('unsupported_claim', 'customer', 'EXPLAIN_ON_TIME_DELIVERY')
        elif policy.get('compensation') and items:
            handoff = timestamp(shipment.get('handed_to_carrier_at'))
            limits = [timestamp(i.get('shipping_limit_date')) for i in items]
            if not handoff or not all(limits):
                return inv.finish()
            seller_late = handoff > max(limits)
            party = 'seller' if seller_late else 'logistics_provider'
            party_id = entities['seller_ids'][0] if seller_late else shipment.get('carrier_id')
            if seller_late and party_id:
                await inv.collect('order-agent', 'get_seller', seller_id=party_id)
            freight = sum((money(i['freight_value']) for i in items), Decimal(0))
            inv.decide('late_delivery_seller' if seller_late else 'late_delivery_logistics',
                       party, 'REFUND_SHIPPING_FEE', freight, oid, party_id,
                       confidence=0.94 if inv.output['data_conflicts'] else 0.98)
        return inv.finish()

    items = await items_for_order()
    payments = await payments_for_order()
    policy = await inv.policy('payments')
    if not items or not payments:
        return inv.finish()
    expected = sum((money(i['price']) + money(i['freight_value']) for i in items), Decimal(0))
    captured = sum((money(p['payment_value']) for p in payments), Decimal(0))
    seen: set[tuple[str, Decimal]] = set()
    duplicates = []
    for payment in payments:
        auth = payment.get('authorization_id')
        key = (auth, money(payment['payment_value']))
        if auth and key in seen:
            duplicates.append(payment)
        seen.add(key)
    if duplicates and policy.get('duplicate_capture'):
        amount = sum((money(p['payment_value']) for p in duplicates), Decimal(0))
        inv.decide('duplicate_charge', 'payment_provider', 'REFUND_DUPLICATE_CAPTURE', amount,
                   duplicates[0]['payment_reference'])
    elif captured > expected and policy.get('overcharge'):
        inv.decide('payment_mismatch', 'platform', 'REFUND_OVERCHARGE', captured - expected, oid)
    elif (len(payments) > 1 and abs(captured - expected) <= Decimal('0.01')
          and policy.get('split_payment')):
        inv.decide('valid_split_payment', 'customer', 'EXPLAIN_VALID_SPLIT_PAYMENT')
    elif abs(captured - expected) <= Decimal('0.01'):
        inv.decide('unsupported_claim', 'customer', 'EXPLAIN_MATCHING_PAYMENT')
    return inv.finish()
