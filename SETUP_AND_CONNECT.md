# Human Setup & Connection Guide (`SETUP_AND_CONNECT.md`)

> **Important:** You do **NOT** need any API keys or accounts to run the core platform!  
> By default (`--mode live`), **Xestal Global Alpha runs 100% FREE ($0 / ₹0)** using `yfinance`, `Yahoo Finance RSS`, localized `Google News RSS`, `SEC EDGAR`, `HKEXnews RSS`, and `Cointelegraph RSS` (`source_tier = "Free News-Only"`).

Follow this guide **only when you want to deploy & connect the optional custom Apify Actor (`apify_actor/`)** for retail social sentiment (Stocktwits, Telegram public previews with views) + Naver Mobile News (KR) + AAStocks EN/TC (HK) + incremental KV dedup state, or optional `Exa.ai` neural search.

---

## Step 1 — Create Free Apify Account & Get Your `APIFY_TOKEN`

1. Go to <https://console.apify.com/sign-up> and create a **Free** account (no credit card required; Apify provides **$5/month free platform credits**).
2. In the Apify Console, click **Settings → Integrations** (direct link: <https://console.apify.com/settings/integrations>).
3. Under **Personal API tokens**, copy your token (starts with `apify_api_...`).
4. **NEVER** paste this token into any `.py`, `.json`, or `.md` file in the repo! You will place it **only** in your local `.env` file (Step 4).

---

## Step 2 — Deploy the Custom Apify Actor (`apify_actor/`)

Choose **either** Option A (CLI, recommended — fastest) **or** Option B (GitHub → Apify Console UI).

### Option A: Deploy via Apify CLI (PowerShell)
1. Node.js is already installed on your machine. Install Apify CLI once:
   ```powershell
   npm install -g apify-cli
   ```
2. Log in (opens your browser to authorize via OAuth — no password typed into terminal):
   ```powershell
   apify login
   ```
3. Push the Actor from inside `apify_actor/`:
   ```powershell
   cd D:\xestal-global-alpha\apify_actor
   apify push
   ```
   *(Lightweight Python Docker build; zero paid proxy usage by default since `useProxy: false`.)*
4. When the build finishes, Apify prints your Actor URL and ID, e.g.:
   `https://console.apify.com/actors/<ACTOR_ID>`  
   and your slug format: `<your-apify-username>/xestal-global-alpha-collector`.

### Option B: Deploy via GitHub → Apify Console
1. Create a **private or public** GitHub repository (e.g. `xestal-global-alpha`) and push `D:\xestal-global-alpha` (verify `.env` is NOT committed — it is already in `.gitignore`!).
2. In Apify Console, go to **Actors → Develop new → Link Git repository**.
3. Paste your repo URL, set **Folder / Path** to `apify_actor`, and click **Save & Build**.
4. After the green **Succeeded** build badge, copy the Actor slug `<your-username>/xestal-global-alpha-collector` (or the 17-character Actor ID).

---

## Step 3 — (Optional) Get an `EXA_API_KEY`

1. If you also want Exa.ai neural search (`--use-exa`), visit <https://dashboard.exa.ai/api-keys>.
2. Create an API key (free starter credits available on Exa).
3. Save it locally for Step 4. If you skip Exa, leave `EXA_API_KEY=` blank.

---

## Step 4 — Configure Local `.env` (Never Committed!)

1. Copy `.env.example` to `.env`:
   ```powershell
   Copy-Item D:\xestal-global-alpha\.env.example D:\xestal-global-alpha\.env
   ```
2. Open `D:\xestal-global-alpha\.env` locally in your editor and fill in **only** the values you want:
   ```ini
   APIFY_TOKEN=apify_api_your_real_token_here
   APIFY_ACTOR_ID=your-apify-username/xestal-global-alpha-collector
   APIFY_PROXY_GROUP=NONE
   EXA_API_KEY=
   SEC_USER_AGENT=XestalGlobalAlpha/0.1 (your-real-email@example.com)
   ```
3. Keep `APIFY_PROXY_GROUP=NONE` to stay at **$0 proxy cost**. Only change to `DATACENTER` if a source starts returning `403`/`429` from default cloud egress.

---

## Step 5 — Verify Without Breaking Free Runs

- **Default 100% Free Run (0 keys used):**
  ```powershell
  uv run python main.py --tickers "AAPL,RELIANCE.NS,0700.HK,005930.KS,BTC-USD" --interval 1d --horizon 1
  ```
- **With Custom Apify Actor Enabled:**
  ```powershell
  uv run python main.py --preset global_mix --interval 1d --horizon 1 --use-apify
  ```
- **With Both Apify + Exa Enabled:**
  ```powershell
  uv run python main.py --preset global_mix --interval 1d --horizon 1 --use-apify --use-exa
  ```
- **Fast Technical Iteration (no Hugging Face download/inference):**
  ```powershell
  uv run python main.py --preset us_tech --skip-sentiment
  ```

---

## What I Need From You Before Deploying / Running a Live Apify Test

If you want **me** to trigger the first live Apify cloud test or verify your deployed Actor end-to-end:
1. Confirm you have created your Apify account and **either** run `apify login && apify push` yourself **or** ask me to guide/verify after login.
2. Put `APIFY_TOKEN` and `APIFY_ACTOR_ID` into your local `D:\xestal-global-alpha\.env` (**do NOT paste secret tokens into chat!** Just tell me *"I've added `APIFY_TOKEN` and `APIFY_ACTOR_ID` to `.env`"*).
3. Tell me which Telegram public channels (if any beyond `cointelegraph`, `WatcherGuru`) you want tracked.
4. *(Optional)* Let me know if you also want `EXA_API_KEY` set in `.env`, and your contact email for `SEC_USER_AGENT` if you query US equities heavily.
5. Confirm explicitly before I run any credit-consuming Apify cloud run (`apify push` / `--use-apify`).
