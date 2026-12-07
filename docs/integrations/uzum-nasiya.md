# Uzum Nasiya (installments / BNPL)

**Status:** fake by default (`UZUM_NASIYA_MODE=fake`). Going live needs a merchant contract with Uzum Nasiya, a token, a category and a unit id, and the answers in [Open questions](#open-questions).

**Spec:** Uzum Nasiya Partner API 1.0.2, `https://developer.uzumbank.uz/en/nasiya`. The adapter is tested against fixtures built from the docs, not recorded answers.

**Code:**
- Adapter: `glowderma/integrations/uzum_nasiya/` (`ports`, `protocol`, `live`, `fake`, `registry`)
- Flows: `glowderma/commerce/uzum_nasiya_flow.py`
- Customer API: `glowderma/commerce/api/customer/views/nasiya.py` (eligibility, tariffs) and `views/payment.py` (`tariff` of `orders/{id}/pay/`); the dev simulator is in `commerce/api/dev/views.py`.

## Model

Nasiya sells the order **in installments** and pays us once a **contract** is active. The customer signs the contract in Nasiya's own WebView; the shop receives the full order total.

- **No callbacks exist.** Nasiya never calls us. `callback` on create is only the browser return URL. The only way to learn a contract was signed is to poll `POST /api/v1/contracts/check-status`.
- **We confirm.** After the customer signs, **we** call `contracts/confirm`; that activates the contract and Nasiya pays us.
- **Cancel is full-only** and works "only in a correct status". A refund is the cancel of the contract.
- **`POST /api/v1/orders` has no idempotency key and there is no lookup by our `ext_order_id`.** The adapter never resends a create that may have left.
- Every call is a `POST` with a Bearer token; HTTP 200 can still carry `status: "error"` or a non-zero `response_code`, so the body is read before an answer is trusted.

Contract statuses: `0` unconfirmed, `1` active, `2` moderation, `3` / `4` overdue, `5` cancelled, `9` closed; `is_signed` is a separate boolean. Buyer statuses: `4` verified (the only one that can buy), registration-type statuses (Nasiya's WebView fixes them), refused statuses (blocked, blacklisted, in debt, "call the centre").

`Payment.amount` is always `Order.total`: the markup the customer pays Nasiya (`total_with_markup`) is stored in `provider_state` for display and never reaches the ledger.

## Flow

1. **Eligibility.** `GET me/uzum-nasiya/eligibility/` (`uzum_nasiya_flow.eligibility`). Uses the customer's **own** phone (`Customer.phone`, never `Order.recipient_phone`; 409 `phone_required` without one). Answers `category` (`verified` | `needs_registration` | `refused`), Nasiya's status code, `can_buy`, the `balance` and, only for `needs_registration`, the registration WebView. Registration happens in Nasiya's WebView and can take hours, so the client sends the customer there **before** they commit to an order. Nasiya unreachable: 503 `provider_unavailable`.
2. **Cart.** `build_cart` / `build_lines` (a pure function, heavily unit-tested) write the order as Nasiya lines: one per order item, a delivery line when `delivery_fee > 0`, with `cashback_used` spread proportionally over the **item** lines (integer division, the rounding remainder on the largest line that has room). A line whose net amount is not a multiple of its quantity is split in two lines of `base` and `base + 1`. A net amount below the quantity becomes one unit; a line that nets to zero is left out. The invariant `sum(price * amount) == Order.total` is checked and a cart that cannot be written (nothing to pay) is refused with 409 `nasiya_tariff_unavailable`. The category and unit ids come from the settings.
3. **Tariffs.** `POST orders/{id}/uzum-nasiya/tariffs/`: eligibility must be verified and `can_buy` (else 409 `nasiya_registration_required` with the WebView in `details.registration_url`, or 409 `nasiya_refused`), then `orders/calculate`. **All** plans come back, including unavailable ones with their `error_message`: the UI shows why, it never hides a plan.
4. **Pay.** `POST orders/{id}/pay/ {"provider": "uzum_nasiya", "tariff": "<tariff id>"}` (`tariff` is required for Nasiya and rejected for any other provider). `PayView.post` calls `uzum_nasiya_flow.prepare_contract` **before** the `@idempotent` method, so no provider call runs inside it or under the Order lock:
   1. Under the Order lock, plan and commit: a live contract of the same tariff returns at once (the stored link; nothing is asked again); the **sign deadline** is `min(now + UZUM_NASIYA_SIGN_TIMEOUT_SECS, reservation_expires_at + PAYMENT_IN_FLIGHT_GRACE_SECONDS - 120 s)`, so it fits inside the reservation instead of refusing the customer; fewer than `UZUM_NASIYA_MIN_SIGN_SECS` left before it is 409 `order_expired`. The deadline is stored per payment (`sign_deadline`) and every rule reads that value.
   2. With no lock: re-check eligibility and that the chosen tariff is in a **fresh** `calculate` and available (409 `nasiya_tariff_unavailable`).
   3. Take the advisory lock `uzum_nasiya:pay:{order_id}` (`commerce.locks.uzum_nasiya_pay_lock`; busy means another tap is creating it, so this one leaves it alone).
   4. A different tariff (or a spent sign window) while the old contract is **unsigned** (status 0, not signed): `cancel_contract`, fail that payment `superseded`, create a new payment row and contract. A contract that is signed, in moderation, active or closed is never replaced: 409 `payment_in_progress`.
   5. `POST /api/v1/orders` with `ext_order_id = <UZUM_NASIYA_ORDER_PREFIX>-<payment id>-<8 hex>`, `callback` = the web return URL, the cart lines.
   6. Re-lock and `attach_transaction(payment.id, str(contract_id), provider_state)` with `tariff`, `period_months`, `month`, `total_with_markup`, `deposit`, `first_payment_date`, `contract_created_at`, `sign_deadline`, `webview_path`, `ext_order_id`.
   The handler returns `web_url = webview_path` and `pay_by` = the earlier of the sign deadline and the reservation end.
5. **A lost create answer.** `NasiyaUnavailable(sent=True)`: the contract may exist and nobody holds a link to it. `create_unknown_at` is stored in `provider_state`, the ERROR alert `uzum_nasiya.create_unknown` is raised (staff cancel the orphan in the Nasiya cabinet), the answer is 503, and **a new create is allowed only after the sign window (plus the margin) has passed** (earlier taps answer 503). `NasiyaUnexpectedAnswer` carrying a contract id is a best-effort cancel of that contract, then 503; an orphan that cannot be cancelled is alerted like a lost answer. A create Nasiya did not process, or definitively rejected, stores nothing and answers 503.
6. **Status sync** (`sync_payment`; outbox `uzum_nasiya.sync_contract` and the beat `commerce.reconcile_uzum_nasiya` every 60 s). `contract_status` is read with no lock held, then `apply_status` decides under the Order lock (the single decision point):

   | Contract | Payment | Effect |
   |---|---|---|
   | `1` active (also `3`, `4`, `9`) | pending / failed | `late_capture_case` picks: `mark_paid`, or a late capture with an automatic refund |
   | `0`, `is_signed`, order still payable | pending | `confirm_contract` **outside the Order lock**: success or 4010 = active (then as above), 4009 = read again next round, unavailable = retry next round |
   | `2` moderation | pending | stays pending and **in flight** (never expired) |
   | `5` cancelled | pending | fails `cancelled_by_provider` |
   | `0`, not signed, now ≥ `sign_deadline` | pending | `cancel_contract`, then fails `sign_expired`; if the cancel fails the payment **stays pending** (the contract might still be signed) and is retried |
   | `0`, payment failed or order no longer awaiting payment | failed / pending | `cancel_contract` (never confirmed), then the contract is marked cancelled |
   | `5` | paid | with a `submitting` refund: the refund is closed; without one: alert `uzum_nasiya.cancelled_after_paid` |

   The customer's order page (`GET me/orders/{id}/`) also enqueues a sync while a Nasiya payment with a contract is pending (deduped per payment per 15 s), so the return page resolves fast without waiting for the beat.
7. **Reconcile** (`uzum_nasiya_flow.reconcile`): pending Nasiya payments with a contract; Nasiya payments failed within 24 h whose contract is not known to be cancelled (`final_checked`); the payments of `submitting` refunds. A no-op while the fake runs under the production settings.

## State rule

`commerce.selectors` and `payments.services.can_fail_unilaterally` apply these rules (`payments.models.nasiya_contract_over`):

- **Attached:** at `contract_created_at`.
- **Open:** while pending.
- **In flight:** until `sign_deadline + 120 s` (`NASIYA_SETTLE_MARGIN`), and **indefinitely** while the last status read shows the contract signed-but-unconfirmed or in moderation (`nasiya_status` / `nasiya_signed` in `provider_state`): a person at Nasiya decides a moderation, the sync resolves the rest.
- While in flight the payment blocks the customer cancel (409 `payment_in_progress`), `DELETE me/`, a provider switch, a Click Prepare and a Payme Create.
- **Unilateral failure** (expiry, admin cancel, switch) is refused while in flight. Once it is over, `expire_reservations`, a customer cancel and an admin cancel fail the payment and enqueue a sync that cancels the unsigned contract at Nasiya so the customer's limit is freed (retried by the reconcile). An admin cancel of an order whose contract is in flight leaves the payment pending; the sync cancels the contract and ends the payment. A contract Nasiya activates after we gave up is a late capture and is refunded automatically.

`provider_state` keys: `tariff`, `period_months`, `month`, `total_with_markup`, `deposit`, `first_payment_date`, `contract_created_at`, `sign_deadline`, `webview_path`, `ext_order_id`, then `nasiya_status`, `nasiya_signed`, `checked_at`, `nasiya_contract_id`, `contract_cancelled_at`, `final_checked`, and on a lost create `create_unknown_at` (+ `orphan_contract_id`). No phone is ever stored; the WebView link and the token are never logged.

## Refunds

A refund is the **cancel of the contract** (`contracts/cancel`, full only). The `refund.submit` handler's Nasiya branch (`uzum_nasiya_flow.submit_refund`):

1. **Always `contract_status` first.** A transport error raises `RetryLater` (nothing was sent). Cancelled already: the refund is `succeeded` (nothing is sent).
2. Claim (compare-and-set, `mark_submitting`) and call `cancel_contract`:
   - accepted: `succeeded`;
   - **4009 / 4005 / 4004** (a contract Nasiya does not cancel: already delivered, active too long, unknown): the claim is released and the refund becomes `manual_required` with reason **`uzum_nasiya_cancel_refused`**, plus the alert `uzum_nasiya.refund_cancel_refused`. Staff settle it in the Nasiya cabinet and resolve the refund;
   - any other definitive refusal: `failed` with `uzum_nasiya_<code>` and the alert `uzum_nasiya.refund_refused`;
   - not processed: the claim is released and the outbox tries again later (`RetryLater`);
   - outcome unknown: the refund stays `submitting` and is **never resent blind**: the reconcile reads the contract again (cancelled: closed) and sends again only after the resend delay.
3. With Nasiya fake under the production settings, new refunds are `manual_required` with reason `uzum_nasiya_fake`.

`Refund.manual_reason` is now 32 characters wide (`payments.0011`), because `uzum_nasiya_cancel_refused` does not fit in 16.

## Settings

| Variable | Default | Notes |
|---|---|---|
| `UZUM_NASIYA_MODE` | `fake` | `fake` or `live`. Never inherits `INTEGRATIONS_MODE`. |
| `UZUM_NASIYA_BASE_URL` | `https://merchants-api.uzumnasiya.uz` | https. The sandbox host is not documented: ask (see below). |
| `UZUM_NASIYA_TOKEN` | — | Required when live. Secret. Sent as the Bearer token. |
| `UZUM_NASIYA_CATEGORY_ID` / `UZUM_NASIYA_UNIT_ID` | `0` | Required (positive) when live: one pair applied to every line. |
| `UZUM_NASIYA_SIGN_TIMEOUT_SECS` | `900` | Between 600 and 1800. The longest the customer has to sign before we cancel the contract (the deadline is clamped to the reservation's grace). |
| `UZUM_NASIYA_MIN_SIGN_SECS` | `300` | Between 120 and 900. The least time left to sign when a contract is created; below it `pay` answers 409 `order_expired`. |
| `UZUM_NASIYA_ORDER_PREFIX` | `gd` | 1-8 lower-case letters or digits; prefix of `ext_order_id`. Use a different one per environment. |

Throttle scope `nasiya` (30 per minute per customer) covers the eligibility and tariffs routes.

**Go-live order:**
1. Load the token and the ids into Vault.
2. Set `UZUM_NASIYA_MODE=live` last.
3. Run `migrate`.
4. Restart the API and the worker, and restart beat so it picks up `commerce-reconcile-uzum-nasiya`.
5. Make one real low-value contract, sign it, check it is confirmed and paid, then one refund (the cancel).

## Fiscal receipts

Not handled. Nasiya pays the shop for the full order total; who fiscalizes an installment sale and with which tax lines is an open question for Nasiya and for the accountant. Go-live waits on it.

## Open questions

These need answers from the Nasiya manager (blocking go-live, not development). The first six are `OPEN QUESTION` placeholders in `integrations/uzum_nasiya/protocol.py` and `live.py`:
1. **Price unit** (`protocol.to_wire_price`): are `price` / `total` in so'm or in tiyin, and may they carry decimals? Assumed whole so'm.
2. **Where `response_code` is** (`protocol.read_envelope`): beside `data` for confirm / cancel; we also read `data.response_code`.
3. **Contract id field** (`protocol.contract_id_of`): `paymart_client` is not described; we read `paymart_client["contract_id"]`, else `["id"]`, and use that id for confirm / check-status / cancel.
4. **Nasiya's own order id** (`protocol.parse_contract`): `paymart_client` may also carry `order_id`; kept, never used as the contract id.
5. **`id` vs `contract_id` of check-status** (`protocol.parse_contract_status`): `contract_id` is read as the echo, `id` ignored.
6. **Category and unit** (`live._contract_line`): mandatory on every line; one configured pair is applied to every line. Is there a per-product mapping, and what are the ids?
7. **Test base URL / sandbox:** what is it, and does it have scripted buyers?
8. **Category / unit reference:** the list of valid ids.
9. **SMS vs WebView signing:** the SMS methods exist (`send-code-sms`, `check-code-sms`) but the flow uses the WebView; which one may a merchant use in production?
10. **Idempotency of create:** is there a way to look a contract up by `ext_order_id`, or an undocumented idempotency key? Without it an orphan contract after a lost answer can only be cancelled by hand.
11. **Min / max order amount** and the per-plan limits, so `settings/public` can show Nasiya disabled with a reason like Alifpay.
12. **Cancel after activation:** until when does `cancel` work on an active contract (delivery, days)? It decides how many refunds are `manual_required`.
13. **Settlement and commission:** when and how does Nasiya pay the shop, what does it deduct, and how does a refund after settlement net out?
14. **Fiscal receipts:** who issues the receipt and with which lines (see above)?
15. **Registration WebView return:** does it return the customer to a URL of ours, and how fast does `buyers/check-status` show the new status?
16. **Delivery line:** `orders/calculate` wants a product id on every line; we send `0` for the delivery fee in `calculate` and none in the contract. Is that accepted?
