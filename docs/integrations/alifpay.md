# Alifpay checkout

**Status:** fake by default (`ALIFPAY_MODE=fake`). Going live needs a contract with Alifpay, a token, a webhook secret and the answers in [Open questions](#open-questions).

**Spec:** Alifpay API v2, `https://docs.alifpay.uz`. The adapter is tested against fixtures built from the docs, not recorded answers.

**Code:**
- Adapter: `glowderma/integrations/alifpay/` (`ports`, `protocol`, `live`, `fake`, `sandbox`, `registry`)
- Flows: `glowderma/commerce/alifpay_flow.py`
- Webhook: `glowderma/commerce/api/webhooks/alifpay.py`

## Model

Hosted checkout, the same shape as [Uzum](uzum.md): we create an **invoice** (`POST /invoice`), send the customer to `<ALIFPAY_CHECKOUT_BASE_URL>/?invoice=<id>`, Alifpay posts a signed webhook, and our own `getInvoice` call is the only source of truth. The webhook body is a hint.

Every call is `POST {ALIFPAY_API_BASE_URL}/<method>` with a JSON body and the `Token` header. Alifpay reports failures **with HTTP 200** and `{"error": {"code", "message"}}`, so the body is read before an answer is trusted (1001/1002/1005/1007/1105 are definitive refusals, 1003/1004 are retryable, 401/403/429 mean "not processed").

## Flow

1. **Create the invoice.** `POST orders/{id}/pay/ {"provider": "alifpay"}`. `PayView.post` calls `alifpay_flow.prepare_invoice` **before** the `@idempotent` method, so no provider call runs inside it or under the Order lock:
   1. Under the Order lock, plan and commit: the pending Alifpay payment row exists, the amount and the reservation window are checked.
   2. Take the advisory lock `alifpay:pay:{order_id}` (`commerce.locks.alifpay_pay_lock`; busy means another tap is creating it, so this one leaves it alone).
   3. Call `POST /invoice`: one item `{name: "Glow Derma #<order>", amount: 1, price: <total in tiyin>}`, `receipt: false`, `redirect_url` and `cancel_url` = the return URL, `webhook_url = <ALIFPAY_WEBHOOK_BASE_URL>/api/v1/webhooks/alifpay/?ref=<payment ref>`, `timeout = ALIFPAY_INVOICE_TIMEOUT_SECS`, `meta {order_id, payment_id}`.
   4. Re-lock and `attach_transaction(payment.id, invoice.id, {invoice_created_at, invoice_expires_at, checkout_url, ref})`.
   The handler then returns the stored link as `web_url`; `pay_by` is the earlier of the reservation end and the invoice's end.
2. **One invoice per payment.** Alifpay has **no way to cancel an unpaid invoice** and `POST /invoice` has no idempotency key. So:
   - While the invoice's timeout runs, every tap returns the stored link; a second invoice is never created.
   - Between the timeout and the settle margin (120 s) nothing is handed out and nothing is replaced: a tap answers 409 `payment_in_progress`.
   - After the margin the row fails `abandoned` and a new row gets a new invoice (`ensure_payable_payment(..., renew=True)`).
   - A create whose answer was lost leaves an orphan invoice nobody holds a link to. It is harmless because its `timeout` is short. The next tap creates a fresh one.
3. **Refusals before anything is sent.**
   - Amount outside Alifpay's range (500 … 200 000 000 so'm per charge): 409 `amount_out_of_range` with `details {provider, min, max}`; nothing is written. `settings/public` carries `payment_limits.alifpay` so web and mobile show Alifpay disabled with the reason.
   - A return URL that is not https: 503 `provider_unavailable`, an ERROR log, nothing sent (Alifpay refuses non-https `redirect_url`, `cancel_url` and `webhook_url`).
   - `now + timeout + 120 s > reservation_expires_at + PAYMENT_IN_FLIGHT_GRACE_SECONDS`: 409 `order_expired`.
4. **Webhook** ([below](#webhook)) enqueues `alifpay.sync_invoice`.
5. **Status sync.** `alifpay.sync_invoice` and the beat `commerce.reconcile_alifpay` (every 2 min) call `getInvoice` with no lock held; `apply_status` then decides under the Order lock (the single decision point):

   | `getInvoice` | Payment | Effect |
   |---|---|---|
   | `SUCCEEDED`, our invoice id, amount exactly equal (the payment's `amount`, else the invoice `price`) | pending / failed | `late_capture_case` picks: `mark_paid`, or a late capture with an automatic refund |
   | `SUCCEEDED`, wrong amount or another invoice id | any | alert `alifpay.status_mismatch`, unchanged |
   | a failure (`DECLINED`, `INSUFFICIENT_FUNDS`, …), in progress, or no payment | pending, invoice **alive** | unchanged: the customer can retry with another card |
   | no success | pending, invoice **over** (timeout + margin) | `payment_failed`: `declined` if the last status was a failure, else `invoice_expired` |
   | `REVERTED` / `PENDING_REVERSAL` | paid, no open refund of ours | alert `alifpay.reverted_after_paid`; the state is left for staff |
   | `REVERTED` | paid, a `submitting` refund of ours | the refund succeeded (`refunded`) |

6. **Reconcile** (beat `commerce.reconcile_alifpay`, a no-op while the fake runs under the production settings):
   - pending Alifpay payments with an invoice;
   - Alifpay payments we failed within 24 h (a capture whose webhooks were all lost), until a read after the invoice's end shows nothing paid;
   - Alifpay payments paid within 2 h (a reversal, see the webhook rules);
   - Alifpay refunds still `submitting`.

## State rule

`commerce.selectors` and `payments.services.can_fail_unilaterally` apply these rules (`payments.models.alifpay_invoice_over`):

- **Attached:** at `invoice_created_at`.
- **Open:** while pending.
- **In flight:** until `invoice_expires_at + 120 s` (`ALIFPAY_SETTLE_MARGIN`).
- While in flight the payment blocks the customer cancel (409 `payment_in_progress`), `DELETE me/`, a provider switch, a Click Prepare and a Payme Create.
- **Unilateral failure** (expiry, admin cancel, switch) is refused while the invoice may still be paid, so the row stays `pending`. A capture that lands after an admin cancel is a late capture and is refunded automatically. A second capture on the same order is the existing `double_payment` late-capture path.

`provider_state` keys written by the flow: `invoice_created_at`, `invoice_expires_at` (ISO instants), `checkout_url`, `ref`, then `alifpay_status`, `checked_at`, `alifpay_payment_id` and `final_checked`. No card, phone or signature is ever stored.

## Webhook

`POST /api/v1/webhooks/alifpay/?ref=<payment ref>` (the trailing slash is optional). Alifpay signs the raw body: `Signature: base64(HMAC-SHA256(ALIFPAY_WEBHOOK_SECRET, raw body))`.

**Alifpay cancels the payment and returns the money if it never gets HTTP 200 (it retries for about an hour).** A wrong secret, a bad deploy or an outage would silently reverse paid orders, so:

- After a valid signature the view **always answers 200**, also for orders we no longer honour (they go through `late_capture_case` and an automatic refund) and for events it ignores. It answers 500 only on an unexpected exception, so Alifpay retries.
- A signature failure answers 401, stores a bounded `rejected:` row and raises the alert `alifpay.webhook_bad_signature` (ids only).
- The beat re-reads recently `paid` payments and alerts on a reversal that we did not request (`alifpay.reverted_after_paid`).

Order of checks:
1. Fake mode under the production settings: 403 `fake_mode`.
2. Body over 16 KiB: 413.
3. `Signature` over the **raw** bytes (`protocol.verify`, constant time) before anything is parsed: else 401. Then the optional `ALIFPAY_ALLOWED_IPS`: else 403.
4. `?ref` must verify with `payment_ref.verify` (it keeps another environment's calls out): else 200 `{"ok": true, "ignored": true}`, stored `foreign_order`.
5. The body is only a hint, in either shape (invoice or payment: `protocol.webhook_fields`). The order's Alifpay payment whose `transaction_id` is the body's invoice id is re-read; without an invoice id the order's pending payments, those failed within 24 h and those paid within 2 h. An invoice that no payment holds: 200 ignored, stored `unknown_invoice`.
6. Event key `"{order_id}:{invoice id or payment id}:{payment status}"`, deduplicated through the inbox; `alifpay.sync_invoice` per matched payment and the inbox row go in one transaction; the answer is 200 `{"ok": true}`.

No Alifpay call runs in the request. The signature, the `ref`, card and phone data are never logged or stored; the stored payload keeps `invoice_id`, `invoice_price`, `payment_id`, `payment_status` and `payment_amount` only. Alifpay documents no source IPs: the signature and the ref are the authentication.

## Refunds

Only **full** refunds exist for card payments (`POST /refundInvoice`, no amount, no idempotency key). Our M1 refunds are always full. The `refund.submit` handler's Alifpay branch (`alifpay_flow.submit_refund`):

1. **Always `getInvoice` first.** A transport error here raises (the outbox retries; nothing was sent).
   - `REVERTED`: the refund is `succeeded` (nothing is sent).
   - `PENDING_REVERSAL`: the refund stays `submitting`; the status sync closes it when `getInvoice` shows `REVERTED`.
   - `SUCCEEDED`: claim (compare-and-set, `mark_submitting`) and call `refundInvoice`.
   - Anything else: alert `alifpay.refund_unexpected_status`, the refund is `unknown` for staff.
2. **The answer.**
   - `REVERTED`: succeeded. `PENDING_REVERSAL`: stays `submitting`.
   - `AlifpayRejected`: `getInvoice` is read again first (1105 duplicate or 1007 may mean it is already reverting); only then the refund fails `alifpay_<code>` for staff, with an alert.
   - `AlifpayNotProcessed`: the claim is released and the outbox tries again.
   - `AlifpayUnavailable` (outcome unknown): the refund stays `submitting`. It is **never resent blind**: the reconciler reads the invoice again, and only an invoice still `SUCCEEDED` after 5 minutes is sent again.
3. With Alifpay fake under the production settings, new refunds are `manual_required` with reason `alifpay_fake`.

## Settings

| Variable | Default | Notes |
|---|---|---|
| `ALIFPAY_MODE` | `fake` | `fake` or `live`. Never inherits `INTEGRATIONS_MODE`. |
| `ALIFPAY_API_BASE_URL` | `https://api.alifpay.uz/v2` | https. The sandbox API host is not documented: ask (see below). |
| `ALIFPAY_CHECKOUT_BASE_URL` | `https://checkout.alifpay.uz` | https. The dev checkout is `https://checkout-dev.alifpay.uz`. |
| `ALIFPAY_TOKEN` | — | Required when live. Secret. Sent as the `Token` header. |
| `ALIFPAY_WEBHOOK_SECRET` | — | Required when live. Secret. HMAC key of the webhook `Signature`; may hold the same value as the token (open question 1). |
| `ALIFPAY_WEBHOOK_BASE_URL` | — | The public https base of this API. Required when live. |
| `ALIFPAY_ALLOWED_IPS` | empty | Optional CIDR list (defence in depth; Alifpay documents no IPs). |
| `ALIFPAY_INVOICE_TIMEOUT_SECS` | `900` | Between 600 and 1800. Sent as the invoice `timeout`. |

The keys are **not** in `PROVIDER_SECRETS`, so deployments without Alifpay keys keep booting; production validates them only when `ALIFPAY_MODE=live`.

**Go-live order:**
1. Load every key above into Vault.
2. Set `ALIFPAY_MODE=live` last.
3. Run `migrate`.
4. Restart the API and the worker, and restart beat so it picks up `commerce-reconcile-alifpay`.
5. Configure nothing in Alifpay's cabinet for the webhook: the URL travels with every invoice.
6. Make one real low-value payment, check the webhook arrives (and is answered 200), then one refund.

## Fiscal receipts

Not sent: the invoice has `receipt: false` and a **single line** priced at the exact order total (`invoice.price == total`, which `apply_status` checks exactly). The catalog holds no per-product fiscal data. Who fiscalizes an online sale when `receipt: false` is an open question for Alifpay and for the accountant; go-live waits on it.

## Open questions

These need answers from Alifpay (blocking go-live, not development):
1. Is the webhook HMAC secret the API `Token`, or a separately issued key?
2. What is the sandbox API host?
3. Is the webhook body the invoice or the payment object? (We read both.)
4. What is the default invoice `timeout`? (We always send one.)
5. Can an invoice be paid again after a failed attempt? (We assume yes: a failure never fails our payment while the invoice is alive.)
6. What are the webhook retry schedule and source IPs?
7. Is `items[].price` per unit? (We send one item with `amount: 1`, so it does not matter.)
8. Does `refundInvoice` answer `REVERTED` synchronously or via `PENDING_REVERSAL`? (We handle both.)
9. Who fiscalizes when `receipt:false`?
