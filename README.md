# Cashline

**[View Full-Screen Screenshot Gallery](https://jackberrycarter.github.io/cashline/)**

A self-hosted household budget register — a checkbook-style cash-flow ledger that
projects your balance forward from your recurring bills and paychecks, so you
can see the tight weeks coming before they arrive. Think YNAB4's register, if
it lived on a box in your house instead of someone else's cloud.

## Easy Install (Windows 11, Linux, or Docker)

Cashline is pure Python with zero third-party packages — no Docker required on
Windows or Linux, and a built-in **First-Run Setup Wizard** walks you through
picking a theme, adding your accounts, entering your paycheck & regular bills,
optional bank sync, and starter budget categories (or trying it with one-click
sample data first).

### Windows 11 (Recommended — no Docker, no terminal hunting)

**Option A — One-line PowerShell install:** Press `Win + X`, pick **Terminal**,
paste this, and hit Enter:

```powershell
irm https://raw.githubusercontent.com/jackberrycarter/cashline/main/install-windows.ps1 | iex
```

**Option B — Download & double-click:** Click **Code → Download ZIP** above,
extract it, and double-click **`Install-Cashline.bat`**.

The installer installs Python automatically if you don't have it yet, sets
Cashline to run quietly in the background on login (with Start Menu shortcuts
and an Uninstaller), and opens the Setup Wizard straight in your browser at
`http://localhost:8787`. By default it stays on **this PC only** (zero
firewall popups), with an optional yes/no prompt during install if you also
want phones on your home Wi-Fi to connect.

### Linux / macOS

```bash
curl -fsSL https://raw.githubusercontent.com/jackberrycarter/cashline/main/install.sh | bash
```

Sets up a background service (`systemd --user`, no `sudo` needed), leaves any
existing budget data untouched, and prints the link to open the Setup Wizard.

### Docker Compose

```bash
git clone https://github.com/jackberrycarter/cashline.git
cd cashline
docker compose up -d
```

Then open `http://localhost:8787` (your data is stored in `./data`).

---

## Why this exists

I used to use YNAB4. It's long discontinued, and the modern replacements
are subscriptions that want your bank login on their servers. I wanted the
part I actually used — a running register with recurring items filled in
ahead of time — running on my own hardware, with my data in a plain file I
can back up.

I'm not a professional programmer. This was built by directing Claude
(Anthropic's AI) through a long series of conversations: I described what I
wanted, reviewed what came back, tested it against my own real data, and
iterated. Same story as my
[nutrient-tracker](https://github.com/jackberrycarter/nutrient-tracker).

## What it does

- **First-run Setup Wizard & Sample Data sandbox:** Fresh installs open a
  guided 5-step wizard (theme & text size, accounts & balances, paychecks &
  regular bills, optional SimpleFIN setup-token claiming, and starter budget
  categories) that automatically fills your forward register — or lets you
  explore with one-click sample data first. Re-openable anytime from
  **Settings → Setup Wizard** without touching existing transactions
- A register per account with a running balance, color-tiered so low
  stretches stand out while you scroll
- **Recurring rules** (weekly / biweekly / monthly / etc.) that fill the
  register forward to a rolling one-year horizon — in bulk ("Generate"), for
  one rule ("Generate this"), or one occurrence at a time ("Add next")
- Hand-edited rows survive regeneration, and deleted occurrences stay deleted
- **Linked transfers** between your own accounts — both legs created
  together, deleted together, and kept balanced if you correct the amount.
  Incoming transfers into your budgeted account can optionally refill a
  specific budget envelope (handy for shared purchases / reimbursements)
- **Bank sync** via [SimpleFIN Bridge](https://beta-bridge.simplefin.org/)
  (optional): pulls real transactions, clears what matches, adds what's
  missing (categorized from that payee's history), and leaves mismatches visible instead of papering over them
- Pending card charges come through the sync as unchecked "pending" rows and
  are swapped for the posted charge when it lands. Each synced account tab
  shows the bank's balance next to the ledger's, and a gap gets explained
  (pending swipes, possible duplicates) instead of being plugged with an
  adjustment
- A manual reconcile (type in the bank's balance) as a fallback
- **Envelope budget** (YNAB4-style) for one account: assign money to
  categories each month, leftovers roll over, overspending comes out of next
  month's Ready to Assign. Ready to Assign is worked out from the real
  balance, so it can't drift from the bank. "Fill from bills" pre-fills from
  your recurring rules
- Keyboard-first entry: a new transaction opens straight into Payee, Tab
  accepts the top payee/category suggestion and moves on, and a repeat payee
  fills in the category it was last given
- **Unified Reports page** (`/#reports`, read-only) with three sub-tabs:
  - **Overview:** Summary tiles, side-by-side interactive **Money In** (by
    source) and **Money Out** donuts (with a **By Category / By Payee**
    toggle — click any slice to drill down and list transactions, click a
    transaction to jump straight to it in the register), plus **Budget vs.
    Actual** bars
  - **Trends:** A live plain-English month-to-date pace summary (ahead/behind
    last month's pace + biggest category movers), monthly Money In vs. Out
    bars, and a clickable month-over-month Trends table
  - **Forecast & Net Worth:** Balance forecast through your fill-through
    horizon and a month-by-month net worth chart with numbered debt payoff
    milestones
- Payee → category auto-guessing, duplicate-entry guard on amount edits,
  one-step undo, payee filter, fixed-width register columns, arithmetic in
  amount fields (`750-350`)
- **Retirement planner** inside the ledger (`/#retirement`, saved with the
  ledger): 401k/Roth accounts with employer match and contribution start/end
  dates, home equity, Social Security for you and a partner (including the
  gap years if one of you retires first), a "sell and downsize" scenario,
  and a separate card for a kid's retirement
- **Theme picker & responsive full-editing mobile view:** Six built-in color
  themes (defaults to **Slate Blue** — plus Midnight, Forest, Graphite Amber,
  Vice Neon, and Daylight) selectable from the top bar or Settings, embedded
  fonts (no external CDN dependencies), collapsible left accounts sidebar on
  desktop with drag-and-drop / button account reordering, Settings popover
  (text size, theme, history, export/import), and an automatic phone layout
  (`<= 820px`) with slide-over accounts, stacked transaction cards, a
  thumb-friendly full-edit bottom sheet, 4-tab bottom navigation, and
  Add-to-Home-Screen support. Also keeps a compact read-only **phone glance
  view** (`/#phone`)
- A stale-tab guard (a tab left open can't save an old copy over newer data),
  and a "Find the cause" button that walks the bank's whole history to
  explain a gap between the bank and the ledger

## Running manually (advanced)

Needs Python 3. That's it — the server is stdlib only, the app is one HTML
file with vanilla JS, no build step.

```bash
python3 ledger-server.py --dir ./data --port 8787
```

Then visit `http://<host>:8787`. For a permanent system-wide Linux install
there's an example hardened systemd unit in `contrib/ledger.service`, and
`deploy-ledger.sh` for pushing app updates with a rolling backup of the
previous version.

Opened directly from disk with no server, `register.html` still works — it
falls back to saving in the browser's local storage.

### Bank sync (optional)

Open **Settings → Setup Wizard → Bank Sync** and paste a SimpleFIN Setup Token
— Cashline claims it automatically, tests the connection live, and saves the
access URL privately in your data dir (`simplefin-access-url`, `chmod 600`,
never sent to the browser). You can also drop a pre-claimed URL into
`simplefin-access-url` by hand. The first sync on each account asks which bank
account it maps to.

## Security

**There is no authentication.** Run it on your LAN or over a VPN like
Tailscale. Do not port-forward it or put it behind a public tunnel.

## Data

Everything lives in `ledger.json` in the data dir, written atomically, with
the last 30 versions kept in `snapshots/`. Back up the data dir and you've
backed up everything.

## License

MIT — see `LICENSE`.
