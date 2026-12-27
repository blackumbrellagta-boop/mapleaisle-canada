# MapleAisle Canada — Automated Daily Deployment Guide

A zero-server static web app that tracks trending household products across Canada (in CAD) and updates itself automatically every morning at **6:00 AM EST** via **GitHub Actions** and **GitHub Pages**.

## Included Files

```text
mapleaisle-canada/
├── .github/
│   └── workflows/
│       └── daily-update.yml   # Daily 6:00 AM EST cron + GitHub Pages deploy
├── data/
│   └── products.json          # Live product snapshot (seeded with 16 verified CA items)
├── scripts/
│   └── fetch_trends.py        # Safe fetcher, scorer, ranker & affiliate link tagger
├── index.html                 # Red-maple-leaf MapleAisle Canada web app
├── requirements.txt           # Minimal Python dependencies
└── README.md                  # This deployment guide
```

## 1. Create a GitHub Repository & Push Files

1. Go to GitHub and create a new **Public** repository named `mapleaisle-canada` (Public repos get free GitHub Pages hosting and generous free Actions minutes).
2. Unzip this starter package on your computer, open a terminal inside the folder, and push it:

```bash
git init
git add .
git commit -m "Initial commit: MapleAisle Canada auto-updating site"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/mapleaisle-canada.git
git push -u origin main
```

## 2. Turn On GitHub Pages

1. In your GitHub repo, open **Settings → Pages**.
2. Under **Build and deployment → Source**, choose **GitHub Actions**.
3. Open the **Actions** tab, select **Daily MapleAisle Canada Update & Deploy**, and click **Run workflow** to trigger your first live build.
4. Once green, your site is live at:
   `https://YOUR_USERNAME.github.io/mapleaisle-canada/ (or your custom domain `mapleaisle.ca`)`

From then on, it runs automatically every morning at `0 11 * * *` UTC (**6:00 AM EST** / 7:00 AM EDT).

## 3. Add Optional Affiliate Keys (GitHub Secrets)

Everything works out of the box with zero API keys. When you're ready to earn affiliate commissions or pull live Google Trends scores from SerpApi, add any of these under **Settings → Secrets and variables → Actions → New repository secret**:

| Secret Name | Purpose |
| --- | --- |
| `AFFILIATE_AMAZON_CA_TAG` | Appends `?tag=yourid-20` to all **Amazon.ca** links |
| `SERPAPI_KEY` | Pulls live 7-day Google Trends CA (`geo=CA`) interest scores |
| `IMPACT_ID` | Adds tracking params to **Walmart.ca** & **Home Depot CA** |
| `CJ_PID` | Adds tracking params to **Canadian Tire** links |
| `RAKUTEN_ID` | Wraps **Best Buy CA**, **Well.ca**, and **Costco.ca** links |

## 4. Test Locally (Optional)

```bash
python3 -m pip install -r requirements.txt
python3 scripts/fetch_trends.py
python3 -m http.server 8000
```

Then open `http://localhost:8000` in your browser. If a network call fails during an automated run, `scripts/fetch_trends.py` automatically preserves the previous `data/products.json` so your live site never goes blank.
