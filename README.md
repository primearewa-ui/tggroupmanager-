# GROUPGUARD — Telegram Group Manager

A Python/FastAPI Telegram bot starter with nested menus, free member verification, basic moderation, premium feature switches, Telegram Stars subscription invoices, owner tools, broadcast, and premium gifting.

## Included in this starter

- `/start`, `/menu`, `/help`, `/setup`, `/premium`, `/groupid`, `/referral`, `/admin`, `/stats`, `/users`, `/groups`, `/broadcast`
- Nested category menus to keep the interface compact
- Free welcome messages, member verification, basic anti-spam, rules, and link filtering
- Premium-gated feature toggles
- Telegram Stars monthly subscription invoice flow (XTR)
- Owner-only broadcast, personal Premium gifts, group Premium grants/revocation, and payment records
- Bot name, descriptions, short description, and command menu configured through Bot API on startup and `/setup`
- Supabase-backed persistence

## Important: review before public launch

This is an initial deployable foundation, not a fully audited commercial release. Test it in a private test group first. The first version uses a simple key/value Supabase table and has a basic broadcast composer. Add robust scheduled jobs, detailed payment ledger/refund support, rate-limit queues, richer group settings editors, audit logs, and privacy/data-export tools before scaling.

Telegram does not provide true glass blur or arbitrary rich UI in normal bot messages. The project uses compact inline keyboards, emoji, HTML formatting, and nested menus for a polished Telegram-native experience.

## 1. Create Supabase database

1. Create a Supabase project.
2. Open SQL Editor.
3. Run the contents of `schema.sql`.
4. Copy the project URL and the **service role** key from Project Settings → API.
5. Keep the service role key private. Never send it in chat or commit it to GitHub.

## 2. Configure environment variables

Copy `.env.example` values into your hosting provider's environment settings:

- `BOT_TOKEN`: token from @BotFather
- `OWNER_ID`: your numeric Telegram user ID (not your @username)
- `WEBHOOK_SECRET`: a long random secret (letters/numbers/underscore/hyphen)
- `BOT_USERNAME`: `GroupGuardManagerBot`
- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY`
- `SUPPORT_URL`: `https://t.me/ahmadxnaseeru`
- `PRO_STARS` and `BUSINESS_STARS`: initial monthly Stars prices

Do not share bot tokens or Supabase service-role credentials.

## 3. Deploy

This app is a standard ASGI service. On a host that supports Python web services:

Build/install:
`pip install -r requirements.txt`

Start:
`uvicorn app:app --host 0.0.0.0 --port $PORT`

Set the public webhook URL after deployment:

`https://api.telegram.org/bot<YOUR_BOT_TOKEN>/setWebhook?url=https://YOUR-DOMAIN/webhook&secret_token=YOUR_WEBHOOK_SECRET`

Use the POST method for production setup if preferred. Telegram's `secret_token` must match `WEBHOOK_SECRET`.

Health check:
`https://YOUR-DOMAIN/health`

## 4. Set your Telegram profile

On startup and when you send `/setup` privately as the owner, the bot submits its display name, description, short description, and command list to Telegram.

Upload the supplied logo image using @BotFather → `/mybots` → GroupGuardManagerBot → Edit Botpic. Telegram bot profile photos are managed separately from the Bot API profile description methods.

## 5. Add to a group

1. Open `https://t.me/GroupGuardManagerBot`.
2. Add it to your test group.
3. Promote it to administrator.
4. Grant only the permissions needed for the features you enable:
   - Delete messages (spam/link cleanup)
   - Restrict members (verification/muting)
   - Ban users (future moderation extensions)
5. Run `/setup` in the group.
6. Use `/menu` and open each category to configure toggles.

Member verification is intended to remain free. It requires the bot to have permission to restrict members. If the permission is missing, the verification restriction cannot be enforced.

## 6. Owner commands

- `/admin` — owner control center
- `/stats` — overview
- `/users` — registered users
- `/groups` — registered groups
- `/broadcast` — prepare an announcement and choose users or groups
- `/giftpremium USER_ID DAYS` — gift a user record premium access
- `/grantpremium CHAT_ID DAYS` — grant group premium
- `/revoke CHAT_ID` — revoke group premium
- `/setup` — refresh bot profile and command menu

Set `OWNER_ID` to your numeric Telegram account ID. The owner check uses this numeric ID, not your username.

## 7. Payments

Telegram Stars are used for digital features sold inside Telegram. The sample invoice flow uses `XTR` and a 30-day subscription period. Confirm current Telegram Stars rules and test with Telegram's payment test flow before accepting real subscriptions.

Stars prices are controlled by `PRO_STARS` and `BUSINESS_STARS`. The sample defaults are 250 and 500 Stars per month; change them after validating your pricing.

## GROUPGUARD update notes (December 2026)

- Fixed the mismatch between personal gifts and group subscriptions. `/giftpremium USER_ID DAYS` now writes a personal entitlement; `/grantpremium GROUP_ID DAYS` writes a group entitlement. Premium checks now recognise either the group's paid plan or the acting administrator's personal gift.
- Added `/groupid` for groups. It returns the numeric group ID and the exact owner grant command.
- Added `/referral` and referral start-link attribution. This currently tracks referred bot starts only; it does not promise or automatically issue rewards.
- Improved Stars checkout errors so the bot returns Telegram's actual invoice error. Pre-checkout validates the XTR currency and configured Stars amount before accepting payment.
- Successful Stars payments are written to the subscription record and a `payment:` ledger entry in the existing `app_data` table. If subscription persistence fails after Telegram confirms payment, the owner is alerted.
- Added payment and gifted-user counts to owner subscription reporting.

### Updating an already deployed Vercel project

1. Keep the same Supabase project and existing `app_data` table. **Do not delete or recreate the table.** This release stores new record types in the existing key/value table, so no destructive SQL migration is required.
2. Replace the deployed project files with the files in this ZIP, preserving your current Vercel project settings and environment variables.
3. Confirm these variables exist in Vercel: `BOT_TOKEN`, `OWNER_ID` (your numeric Telegram ID), `WEBHOOK_SECRET`, `BOT_USERNAME`, `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `PRO_STARS`, and `BUSINESS_STARS`.
4. Redeploy. Keep the existing Telegram webhook URL and secret; this update does not change `/webhook`.
5. In Telegram, privately send `/start` to the bot. Then use `/setup` as the owner.
6. In a test group, add the bot, promote it to administrator with delete/restrict permissions, then run `/setup` and `/groupid`.
7. To gift a person, run privately: `/giftpremium USER_ID 30`. The recipient must have started the bot privately to receive the notification; the entitlement is saved even if Telegram cannot deliver the message.
8. To gift a group, copy its `/groupid` result and run privately: `/grantpremium GROUP_ID 30`.
9. To test a real Stars purchase, the purchasing group admin must first privately send `/start` to the bot. Return to the group, open Premium Plans, and press Subscribe. Verify the successful payment message and then press Check subscription.

**Important payment note:** the bot uses Telegram Stars (`XTR`) and the configured values `PRO_STARS` / `BUSINESS_STARS`. Set those to the actual prices you intend to charge before public launch. A successful Telegram payment and a saved Supabase subscription are both required; monitor `/admin` → Subscriptions and `/stats` after test purchases. This code cannot guarantee payment settlement or production reliability without live tests.

## Current limitations to address before scaling

- Add a dedicated subscription/payment ledger and reliable reconciliation.
- Handle `successful_payment` and subscription cancellation/expiry with automated scheduled checks.
- Add a proper multi-step broadcast confirmation and chunked queue with retry/backoff.
- Add persistent verification expiry and cleanup for users who never verify.
- Add configurable welcome/rules/blocked-word editors inside the bot.
- Add admin-role checks for every group configuration callback.
- Add comprehensive tests, monitoring, backups, and privacy controls.
- The sample uses a simple rate-history record for spam detection; tune it for production load. Referral attribution is basic and does not yet provide automated rewards. Telegram animated/custom emoji require Telegram custom-emoji IDs and suitable account/chat support; normal Unicode emoji in messages are not animated.
