# Pension statements on WhatsApp

Members send a WhatsApp message, verify who they are with a one-time code, and
get two things: their **balance** and their **statement as a password-protected PDF**.

This runs on the official Meta WhatsApp Cloud API — real messages to a real
WhatsApp number, not a simulation.

---

## What happens in a conversation

```
Member                              Bot
──────                              ───
hi                        →
                          ←         Welcome. Send your member number or national ID.
EPPS1001                  →
                          ←         Code sent to the number on your record (+2547** *** *53)
                                    [a 6-digit code arrives on the number held on record]
482913                    →
                          ←         Verified ✅  1 — Balance   2 — Statement
1                         →
                          ←         Balance as at 03 Dec 2026: KES 157,959.31 …
2                         →
                          ←         [Statement_EPPS1001_….pdf]
                                    Opens with your national ID number
```

Safeguards built in:

| Rule | Behaviour |
|---|---|
| The code goes to the number **on record** | not to whichever number happens to be chatting |
| Codes are stored hashed | never in clear text, and never written to the audit log |
| Code expires | after 5 minutes |
| Wrong codes | 3 attempts, then the attempt is stopped |
| Code requests | at most 3 per number per hour |
| Verified session | 15 minutes of inactivity, then verification repeats |
| Statement PDF | AES-encrypted, opens only with the member's national ID |
| Webhook POSTs | rejected unless signed by Meta (`X-Hub-Signature-256`) |

---

## The data is synthetic

`app/seed.py` invents 20 members — names, member numbers, national IDs, phone
numbers and several years of contribution history (mostly M-Pesa, flexible
amounts, half-yearly interest, annual fee). **No real member data is used
anywhere in this project.** The seed is deterministic, so the same demo members
come back after every restart and your demo member number stays stable.

To see the members and their balances:

```bash
python -m app.seed --reset
```

### Connecting the real system later

Everything reads member data through one small interface, `app/providers/base.py`
— five methods. When the admin system or the new vendor's API becomes available,
write a second class with those five methods and change one line in
`app/providers/__init__.py`. Nothing else in the project needs to change.

---

## Setting it up

You need: a GitHub account, a Render account (free, no card), and your Meta app
with the WhatsApp product added.

### 1. Put the code on GitHub

Create a new **private** repository, then upload this folder to it. The
`.gitignore` already keeps `.env` and the database out of the repo.

### 2. Create the Render service

1. Go to **render.com → New → Web Service** and connect the GitHub repository.
2. Render reads `render.yaml` and fills in the build and start commands itself.
3. Pick the **Free** plan and deploy.

You'll get a URL like `https://pension-whatsapp-bot.onrender.com`.

### 3. Set the environment variables

In the Render service, open **Environment** and set:

| Variable | Where it comes from |
|---|---|
| `WHATSAPP_TOKEN` | Meta app → WhatsApp → API Setup → temporary access token |
| `WHATSAPP_PHONE_NUMBER_ID` | the same screen, under "From" |
| `WHATSAPP_APP_SECRET` | Meta app → App settings → Basic → App secret |
| `WHATSAPP_VERIFY_TOKEN` | Render generates one — copy it, you need it in step 4 |
| `DEMO_PHONE` | **your own** WhatsApp number as `2547XXXXXXXX` |

`DEMO_PHONE` attaches your number to member **EPPS1001**, so the one-time codes
arrive on your phone during the demo.

### 4. Point Meta at the webhook

In your Meta app → **WhatsApp → Configuration → Webhook → Edit**:

- **Callback URL:** `https://your-service.onrender.com/webhook`
- **Verify token:** the `WHATSAPP_VERIFY_TOKEN` value from step 3

Click **Verify and save**. Then under **Webhook fields**, subscribe to
**`messages`**. Without that subscription nothing will ever reach the bot.

### 5. Add your number as a recipient

A Meta **test number** can only message numbers you've added. In
**WhatsApp → API Setup**, under "To", add your own WhatsApp number and confirm
the code Meta sends you. Up to five numbers can be added this way — enough for a
demo with your management.

### 6. Say hello

Message the test number from your phone: `hi`

---

## Checking things before you demo

```bash
python -m app.check                      # are the token and phone number ID valid?
python -m app.check --send 2547XXXXXXXX  # send yourself a test message
python -m tests.test_flow                # run the full conversation test suite
```

`app.check` is worth running right before any demo — it catches an expired
token in five seconds instead of in front of an audience.

---

## Two things to know before a live demo

**The temporary token expires after 24 hours.** For anything beyond a quick
test, create a permanent one: Meta **Business Settings → Users → System users →
Add**, give it the Admin role on the app, then **Generate new token** with the
`whatsapp_business_messaging` and `whatsapp_business_management` permissions.
Put that value in `WHATSAPP_TOKEN` instead.

**The free Render service sleeps after about 15 minutes idle.** The first
message after a pause takes roughly 40 seconds while it wakes. Send one message
a minute or two before any demo so it's already awake.

---

## Running it on your own machine

```bash
pip install -r requirements.txt
cp .env.example .env          # then fill in the values
python -m app.seed --reset --demo-phone 2547XXXXXXXX
uvicorn app.main:app --reload --port 8000
```

To let Meta reach a local machine you need a tunnel (`ngrok http 8000`) and the
`https://…ngrok…` URL goes in the webhook callback field instead. Deploying to
Render is simpler and doesn't depend on your laptop being on.

---

## When this becomes real

Three things change on the way from prototype to production:

1. **Member data** — swap the provider, as described above.
2. **One-time codes** — Meta only allows free-form messages within 24 hours of a
   member's last message. Once codes go to a member's number on record (rather
   than the number chatting, as in the demo), they must be sent as an approved
   **authentication template**. The code for that is already here: create the
   template in WhatsApp Manager, then set `OTP_TEMPLATE_NAME` and the bot uses
   it automatically.
3. **Storage** — SQLite on an ephemeral disk is right for a prototype. Sessions
   and codes reset whenever the service restarts, which is harmless here.

---

## What's in the project

```
app/
  main.py          FastAPI webhook — verification handshake, message receipt
  conversation.py  what the bot says and does; returns actions, makes no network calls
  auth.py          member lookup, one-time codes, sessions, lockout, rate limits
  statement.py     the PDF: layout, then AES encryption with the national ID
  whatsapp.py      Meta Cloud API client — text, buttons, media upload, templates
  providers/       the seam between the bot and wherever member data lives
  seed.py          synthetic members and contribution history
  check.py         pre-flight credential check
  db.py, util.py, config.py
tests/test_flow.py whole conversation, end to end, no network
render.yaml        deployment configuration
```
