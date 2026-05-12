"""
Fetches ad performance data from the Meta Marketing API and writes it
to .agents/meta-ad-performance.md for the ad-creative skill to read.

Run manually or schedule via Windows Task Scheduler / cron.

Requires:
    pip install requests python-dotenv

Credentials (set in .env at project root):
    META_ACCESS_TOKEN   — System User access token from Meta Business Manager
    META_AD_ACCOUNT_ID  — Your ad account ID (digits only, e.g. 1234567890)

Ad scripts:
    Paste past ad scripts into ad-scripts.md using ## Ad Name as section headers.
    Names are matched case-insensitively against Meta ad names. Matched ads appear
    in the "Script vs. Performance" section of the output.
"""

import os
import re
import requests
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ACCESS_TOKEN = os.getenv("META_ACCESS_TOKEN")
AD_ACCOUNT_ID = os.getenv("META_AD_ACCOUNT_ID")
OUTPUT_FILE = Path(__file__).parent.parent / ".agents" / "meta-ad-performance.md"
SCRIPTS_FILE = Path(__file__).parent / "ad-scripts.md"
DATE_RANGE = "last_30d"
API_BASE = "https://graph.facebook.com/v20.0"

INSIGHT_FIELDS = "ad_name,campaign_name,spend,impressions,clicks,ctr,cpc,actions,action_values,frequency,objective"


def api_get(path, params):
    params["access_token"] = ACCESS_TOKEN
    resp = requests.get(f"{API_BASE}/{path}", params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def calc_roas(actions, action_values, spend):
    spend = float(spend) if spend else 0
    if spend == 0:
        return "—"
    purchase_value = 0
    if action_values:
        for av in action_values:
            if av.get("action_type") == "offsite_conversion.fb_pixel_purchase":
                purchase_value = float(av.get("value", 0))
    if purchase_value == 0:
        return "—"
    return f"{purchase_value / spend:.2f}x"


def load_ad_scripts():
    """Parse ad-scripts.md into {lowercase_ad_name: script_text}."""
    if not SCRIPTS_FILE.exists():
        return {}

    content = SCRIPTS_FILE.read_text(encoding="utf-8")
    # Strip HTML comments
    content = re.sub(r"<!--.*?-->", "", content, flags=re.DOTALL)

    scripts = {}
    current_name = None
    current_lines = []

    for line in content.splitlines():
        if line.startswith("## "):
            if current_name is not None:
                text = "\n".join(current_lines).strip()
                if text:
                    scripts[current_name.lower()] = (current_name, text)
            current_name = line[3:].strip()
            current_lines = []
        elif current_name is not None:
            current_lines.append(line)

    if current_name is not None:
        text = "\n".join(current_lines).strip()
        if text:
            scripts[current_name.lower()] = (current_name, text)

    return scripts


def fetch_ad_insights():
    data = api_get(
        f"act_{AD_ACCOUNT_ID}/insights",
        {
            "level": "ad",
            "fields": INSIGHT_FIELDS,
            "date_preset": DATE_RANGE,
            "limit": 100,
            "sort": "spend_descending",
        },
    )
    return data.get("data", [])


def fetch_campaign_insights():
    data = api_get(
        f"act_{AD_ACCOUNT_ID}/insights",
        {
            "level": "campaign",
            "fields": "campaign_name,objective,spend,impressions,clicks,ctr,actions,action_values",
            "date_preset": DATE_RANGE,
            "limit": 50,
        },
    )
    return data.get("data", [])


def fetch_account_summary():
    data = api_get(
        f"act_{AD_ACCOUNT_ID}/insights",
        {
            "level": "account",
            "fields": "spend,impressions,clicks,actions,action_values",
            "date_preset": DATE_RANGE,
        },
    )
    rows = data.get("data", [])
    return rows[0] if rows else {}


def derive_patterns(ads, top_n=5):
    top = sorted(ads, key=lambda a: float(a.get("ctr") or 0), reverse=True)[:top_n]
    bottom = sorted(ads, key=lambda a: float(a.get("ctr") or 0))[:top_n]
    return top, bottom


def fmt_row(cells):
    return "| " + " | ".join(str(c) for c in cells) + " |"


def build_script_vs_performance(ads, scripts):
    """Section showing each matched ad's script alongside its metrics, sorted by CTR."""
    if not scripts:
        return []

    sorted_ads = sorted(ads, key=lambda a: float(a.get("ctr") or 0), reverse=True)

    matched = [
        (ad, scripts[ad.get("ad_name", "").lower()])
        for ad in sorted_ads
        if ad.get("ad_name", "").lower() in scripts
    ]
    unmatched_script_names = {
        original for key, (original, _) in scripts.items()
        if key not in {ad.get("ad_name", "").lower() for ad in ads}
    }

    lines = [
        "---",
        "",
        "## Script vs. Performance",
        f"_Scripts matched to {len(matched)} of {len(scripts)} entries in ad-scripts.md — sorted by CTR._",
        "",
    ]

    if not matched:
        lines += [
            "_No scripts matched any fetched ad. Check that ## headings in ad-scripts.md_",
            "_match the ad names shown in Meta Ads Manager (matching is case-insensitive)._",
            "",
        ]
    else:
        # Median CTR across matched ads used to label top vs. weak
        ctrs = sorted(float(ad.get("ctr") or 0) for ad, _ in matched)
        median_ctr = ctrs[len(ctrs) // 2] if ctrs else 0

        for rank, (ad, (original_name, script_text)) in enumerate(matched, 1):
            ctr = float(ad.get("ctr") or 0)
            roas = calc_roas(ad.get("actions"), ad.get("action_values"), ad.get("spend"))
            spend = float(ad.get("spend") or 0)
            label = "WINNER" if ctr >= median_ctr else "WEAK"

            lines.append(f"### #{rank} — {ad.get('ad_name', '—')} [{label}]")
            lines.append("")
            lines.append(f"**CTR:** {ctr:.2f}% &nbsp;|&nbsp; **ROAS:** {roas} &nbsp;|&nbsp; **Spend:** ${spend:,.2f} &nbsp;|&nbsp; **Campaign:** {ad.get('campaign_name', '—')}")
            lines.append("")

            for script_line in script_text.splitlines():
                lines.append(f"> {script_line}" if script_line else ">")

            lines += ["", "---", ""]

    if unmatched_script_names:
        lines += [
            "### Scripts with no matching ad data",
            "_These entries in ad-scripts.md didn't match any fetched ad name:_",
            "",
        ]
        for name in sorted(unmatched_script_names):
            lines.append(f"- `{name}`")
        lines += [
            "",
            "_Either the ad isn't in the last 30 days, or the name doesn't match exactly._",
            "",
        ]

    return lines


def build_markdown(account, campaigns, ads, scripts):
    top_ads, bottom_ads = derive_patterns(ads)

    total_spend = float(account.get("spend") or 0)
    overall_roas = calc_roas(
        account.get("actions"), account.get("action_values"), total_spend
    )

    lines = [
        "# Meta Ad Performance Data",
        "<!-- Auto-generated by fetch-meta-ads.py — do not edit manually -->",
        f"<!-- Last updated: {datetime.now().strftime('%Y-%m-%d %H:%M')} -->",
        "",
        "## Account",
        f"- **Ad Account ID:** {AD_ACCOUNT_ID}",
        f"- **Date Range:** Last 30 days",
        f"- **Total Spend:** ${total_spend:,.2f}",
        f"- **Overall ROAS:** {overall_roas}",
        "",
        "---",
        "",
        "## Top Performing Ads",
        "",
        fmt_row(["Ad Name", "Campaign", "Spend", "CTR", "CPC", "ROAS", "Impressions"]),
        fmt_row(["---"] * 7),
    ]

    for ad in top_ads:
        roas = calc_roas(ad.get("actions"), ad.get("action_values"), ad.get("spend"))
        lines.append(fmt_row([
            ad.get("ad_name", "—"),
            ad.get("campaign_name", "—"),
            f"${float(ad.get('spend') or 0):,.2f}",
            f"{float(ad.get('ctr') or 0):.2f}%",
            f"${float(ad.get('cpc') or 0):.2f}",
            roas,
            f"{int(ad.get('impressions') or 0):,}",
        ]))

    lines += [
        "",
        "---",
        "",
        "## Underperforming Ads",
        "",
        fmt_row(["Ad Name", "Campaign", "Spend", "CTR", "CPC", "ROAS", "Impressions"]),
        fmt_row(["---"] * 7),
    ]

    for ad in bottom_ads:
        roas = calc_roas(ad.get("actions"), ad.get("action_values"), ad.get("spend"))
        lines.append(fmt_row([
            ad.get("ad_name", "—"),
            ad.get("campaign_name", "—"),
            f"${float(ad.get('spend') or 0):,.2f}",
            f"{float(ad.get('ctr') or 0):.2f}%",
            f"${float(ad.get('cpc') or 0):.2f}",
            roas,
            f"{int(ad.get('impressions') or 0):,}",
        ]))

    lines += [
        "",
        "---",
        "",
        "## Winning Patterns",
        "_Derived from top 5 ads by CTR — review manually for copy themes._",
        "",
    ]
    for ad in top_ads:
        lines.append(f"- **{ad.get('ad_name', '—')}** — CTR: {float(ad.get('ctr') or 0):.2f}%, ROAS: {calc_roas(ad.get('actions'), ad.get('action_values'), ad.get('spend'))}")

    lines += [
        "",
        "## Dead Angles",
        "_Derived from bottom 5 ads by CTR — avoid these patterns._",
        "",
    ]
    for ad in bottom_ads:
        lines.append(f"- **{ad.get('ad_name', '—')}** — CTR: {float(ad.get('ctr') or 0):.2f}%")

    lines += [
        "",
        "---",
        "",
        "## Campaign Breakdown",
        "",
        fmt_row(["Campaign", "Objective", "Spend", "Impressions", "Clicks", "CTR", "ROAS"]),
        fmt_row(["---"] * 7),
    ]

    for c in campaigns:
        roas = calc_roas(c.get("actions"), c.get("action_values"), c.get("spend"))
        lines.append(fmt_row([
            c.get("campaign_name", "—"),
            c.get("objective", "—"),
            f"${float(c.get('spend') or 0):,.2f}",
            f"{int(c.get('impressions') or 0):,}",
            f"{int(c.get('clicks') or 0):,}",
            f"{float(c.get('ctr') or 0):.2f}%",
            roas,
        ]))

    lines += [
        "",
        "---",
        "",
        "## Frequency Warning",
        "_Ads with frequency > 3.5 may have audience fatigue._",
        "",
    ]

    fatigued = [a for a in ads if float(a.get("frequency") or 0) > 3.5]
    if fatigued:
        lines.append(fmt_row(["Ad Name", "Frequency", "Impressions"]))
        lines.append(fmt_row(["---"] * 3))
        for ad in fatigued:
            lines.append(fmt_row([
                ad.get("ad_name", "—"),
                f"{float(ad.get('frequency') or 0):.1f}",
                f"{int(ad.get('impressions') or 0):,}",
            ]))
    else:
        lines.append("_No ads above 3.5 frequency._")

    lines += ["", *build_script_vs_performance(ads, scripts)]

    return "\n".join(lines) + "\n"


def main():
    if not ACCESS_TOKEN or not AD_ACCOUNT_ID:
        print("ERROR: Set META_ACCESS_TOKEN and META_AD_ACCOUNT_ID in your .env file.")
        return

    scripts = load_ad_scripts()
    if scripts:
        print(f"Loaded {len(scripts)} ad script(s) from ad-scripts.md")
    else:
        print("No ad-scripts.md found or empty — skipping Script vs. Performance section")

    print("Fetching account summary...")
    account = fetch_account_summary()

    print("Fetching campaign insights...")
    campaigns = fetch_campaign_insights()

    print("Fetching ad-level insights...")
    ads = fetch_ad_insights()

    print(f"  {len(ads)} ads found, {len(campaigns)} campaigns")

    md = build_markdown(account, campaigns, ads, scripts)
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(md, encoding="utf-8")
    print(f"Written to {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
