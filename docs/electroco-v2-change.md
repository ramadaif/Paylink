# ElectroCo v2 change request (Member 2)

## What changed (brief)
ElectroCo announced v2:
- field names changed
- amounts moved from pounds to piasters
- every request must be signed

## How we handled it (modifiability)
We kept the **Payment Processing** code using the same `BillerAdapter` interface.
Only the ElectroCo integration changes:

- Added `app/billers/adapters/electroco_v2.py` (new adapter)
- Added `mocks/electroco_v2/app.py` (mock for v2 contract)
- Updated `app/billers/factory.py` to select `electroco_v2` by config
- Added tests `tests/test_electroco_v2.py`

No changes were needed in:
- payment state machine / timeout handling
- callback handling
- reconciliation
- other biller adapters (TopUpNet)

## v2 mapping (simple)
- `meter_number` -> `meter_code`
- `amount` (EGP string) -> `amount_piasters` (int)
- `reference` -> `payment_ref`
- response `status` -> `state`, `provider_reference` -> `provider_ref`
- signature header: `X-ElectroCo-Signature` (HMAC-SHA256 of `METHOD|PATH|BODY`)

## Config switch
Use adapter `electroco_v2` and provide `options.secret` in `BillerConfig`.
