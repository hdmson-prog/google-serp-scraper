"""
=============================================================================
  SERP-to-Sheet Scraper  v2
  Automated Google search scraping → contact enrichment → CSV/Google Sheets
=============================================================================

REQUIREMENTS:
    pip install requests beautifulsoup4 lxml fake-useragent gspread
                google-auth tqdm colorama

USAGE:
    python serp_scraper.py
    python serp_scraper.py --pages 5 --output my_leads.csv
    python serp_scraper.py --debug   ← saves raw HTML so you can inspect it

LEGAL NOTE:
    Always respect robots.txt and Terms of Service.
    Add delays between requests. This script uses polite rate-limiting.
=============================================================================
"""

import csv
import json
import re
import time
import random
import logging
import argparse
from dataclasses import dataclass, field, asdict
from datetime import datetime
from urllib.parse import urlparse, urlencode
from typing import Optional

import requests
from bs4 import BeautifulSoup
from fake_useragent import UserAgent
from tqdm import tqdm
from colorama import Fore, Style, init as colorama_init

colorama_init(autoreset=True)

# ─────────────────────────────────────────────
#  LOGGING
# ─────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("serp_scraper.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)


# ─────────────────────────────────────────────
#  CONFIGURATION  <- edit your queries here
# ─────────────────────────────────────────────
@dataclass
class Config:
    queries: list = field(default_factory=lambda: [
        '"wheel hub bearing" distributor Dubai -alibaba.com -amazon.com',
        '"wheel hub bearing" supplier UAE',
        '"wheel hub bearing" wholesaler "United Arab Emirates" contact',
    ])

    results_per_query: int = 100
    pages_per_query: int = 10

    # Polite delays in seconds - do not lower these or Google will block you
    delay_between_pages: tuple = (4, 8)
    delay_between_queries: tuple = (10, 18)
    delay_between_enrichment: tuple = (1, 3)

    output_csv: str = "leads.csv"
    output_json: str = "leads.json"

    # Google Sheets (optional)
    google_sheets_enabled: bool = False
    google_credentials_file: str = "credentials.json"
    google_sheet_name: str = "SERP Leads"

    # Proxy pool (optional) - add your proxies here if Google blocks you
    proxies: list = field(default_factory=list)

    # Debug mode: saves raw Google HTML to disk so you can inspect it
    debug: bool = False


CONFIG = Config()

# Domains to skip during scraping (marketplaces, social media, etc.)
SKIP_DOMAINS = {
    "youtube.com", "facebook.com", "twitter.com", "x.com", "instagram.com",
    "wikipedia.org", "linkedin.com", "pinterest.com", "reddit.com",
    "alibaba.com", "amazon.com", "aliexpress.com", "made-in-china.com",
    "indiamart.com", "tradekey.com", "globalsources.com", "dhgate.com",
    "ebay.com", "etsy.com", "tiktok.com", "quora.com",
}

GOOGLE_DOMAINS = {
    "google.com", "www.google.com", "maps.google.com",
    "translate.google.com", "support.google.com",
    "accounts.google.com", "policies.google.com",
}


# ─────────────────────────────────────────────
#  DATA MODEL
# ─────────────────────────────────────────────
@dataclass
class Lead:
    query: str = ""
    rank: int = 0
    url: str = ""
    domain: str = ""
    title: str = ""
    snippet: str = ""
    emails: list = field(default_factory=list)
    phones: list = field(default_factory=list)
    linkedin_profiles: list = field(default_factory=list)
    contact_page_url: str = ""
    company_name: str = ""
    scraped_at: str = field(
        default_factory=lambda: datetime.utcnow().isoformat()
    )

    def to_flat_dict(self):
        d = asdict(self)
        d["emails"] = "; ".join(self.emails)
        d["phones"] = "; ".join(self.phones)
        d["linkedin_profiles"] = "; ".join(self.linkedin_profiles)
        return d


# ─────────────────────────────────────────────
#  HTTP SESSION
# ─────────────────────────────────────────────
class Session:
    ACCEPT_LANGUAGES = [
        "en-US,en;q=0.9",
        "en-GB,en;q=0.9",
        "en-US,en;q=0.9,de;q=0.8",
    ]

    def __init__(self, proxies):
        self._ua = UserAgent()
        self._proxies = proxies
        self._session = requests.Session()

    def _headers(self):
        return {
            "User-Agent": self._ua.random,
            "Accept-Language": random.choice(self.ACCEPT_LANGUAGES),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            # Do NOT set Accept-Encoding manually — let requests handle
            # decompression automatically. Setting it manually causes the raw
            # compressed bytes to be returned without decoding, producing the
            # garbled hex output you saw in the debug file.
            "Referer": "https://www.google.com/",
            "DNT": "1",
            "Upgrade-Insecure-Requests": "1",
        }

    def _proxy(self):
        if not self._proxies:
            return None
        p = random.choice(self._proxies)
        return {"http": p, "https": p}

    def get(self, url, **kwargs):
        kwargs.setdefault("timeout", 20)
        kwargs["headers"] = self._headers()
        proxy = self._proxy()
        if proxy:
            kwargs["proxies"] = proxy
        try:
            resp = self._session.get(url, **kwargs)
            resp.raise_for_status()
            # Force correct text decoding — Google always serves UTF-8
            resp.encoding = "utf-8"
            return resp
        except requests.RequestException as exc:
            log.warning(f"Request failed for {url}: {exc}")
            raise


# ─────────────────────────────────────────────
#  GOOGLE SERP SCRAPER
# ─────────────────────────────────────────────
class GoogleSerpScraper:
    BASE = "https://www.google.com/search"

    def __init__(self, session, cfg):
        self._s = session
        self._cfg = cfg

    def build_url(self, query, start=0):
        params = {"q": query, "num": 10, "start": start, "hl": "en"}
        return f"{self.BASE}?{urlencode(params)}"

    def _is_skip_domain(self, netloc):
        netloc = netloc.lower().lstrip("www.")
        if netloc in GOOGLE_DOMAINS or netloc.replace("www.", "") in GOOGLE_DOMAINS:
            return True
        for skip in SKIP_DOMAINS:
            if skip in netloc:
                return True
        return False

    def parse_results(self, html, query, start_rank):
        soup = BeautifulSoup(html, "lxml")
        leads = []
        seen_urls = set()
        rank = start_rank

        # ── PRIMARY STRATEGY: anchor tags with h3 children ──────────────────
        # Every organic Google result has an <a> wrapping an <h3> title.
        # This is the most reliable signal across all Google HTML versions.
        for a in soup.find_all("a", href=True):
            href = a.get("href", "")

            # Must be a real external URL
            if not href.startswith("http"):
                continue

            parsed = urlparse(href)
            if not parsed.netloc:
                continue
            if self._is_skip_domain(parsed.netloc):
                continue

            # Must contain an h3 (title) — this is what separates organic
            # results from footer links, nav links, etc.
            h3 = a.find("h3")
            if not h3:
                continue

            title = h3.get_text(" ", strip=True)
            if not title:
                continue

            clean_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")
            if clean_url in seen_urls:
                continue
            seen_urls.add(clean_url)

            # Try to grab snippet from sibling/parent elements
            snippet = ""
            parent = a.parent
            for _ in range(4):
                if parent is None:
                    break
                # Look for a div/span sibling that isn't the title
                for sibling in parent.find_all(["div", "span"], recursive=False):
                    if sibling.find("h3"):
                        continue
                    text = sibling.get_text(" ", strip=True)
                    if len(text) > 40:
                        snippet = text[:300]
                        break
                if snippet:
                    break
                parent = parent.parent

            lead = Lead(
                query=query,
                rank=rank,
                url=clean_url,
                domain=parsed.netloc.lstrip("www."),
                title=title,
                snippet=snippet,
            )
            leads.append(lead)
            rank += 1

        # ── FALLBACK: if primary found nothing, extract ALL external links ───
        # Happens when Google uses JavaScript rendering or changes layout.
        if not leads:
            log.info("  Primary strategy found nothing, trying fallback…")
            for a in soup.find_all("a", href=True):
                href = a.get("href", "")
                if not href.startswith("http"):
                    continue
                parsed = urlparse(href)
                if not parsed.netloc or self._is_skip_domain(parsed.netloc):
                    continue
                clean_url = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
                if clean_url in seen_urls:
                    continue
                seen_urls.add(clean_url)
                lead = Lead(
                    query=query,
                    rank=rank,
                    url=clean_url,
                    domain=parsed.netloc.lstrip("www."),
                    title=a.get_text(" ", strip=True)[:120],
                )
                leads.append(lead)
                rank += 1

        return leads

    def _is_blocked(self, resp):
        if resp.status_code == 429:
            return True
        if "sorry/index" in resp.url:
            return True
        if len(resp.text) < 5000 and "unusual traffic" in resp.text.lower():
            return True
        return False

    def scrape_query(self, query):
        all_leads = []
        print(f"\n{Fore.CYAN}Scraping:{Style.RESET_ALL} {query}")

        for page in range(self._cfg.pages_per_query):
            start = page * 10
            url = self.build_url(query, start)
            log.info(f"  Page {page + 1} → {url}")

            try:
                resp = self._s.get(url)
            except requests.RequestException:
                log.warning(f"  Skipping page {page + 1} (request failed)")
                break

            if self._is_blocked(resp):
                log.error(
                    "\n  BLOCKED by Google (CAPTCHA / rate limit).\n"
                    "  -> Wait 15-30 minutes before retrying\n"
                    "  -> Or add proxies to Config.proxies\n"
                )
                break

            # Always save HTML in debug mode
            if self._cfg.debug:
                fname = f"debug_q{self._cfg.queries.index(query) + 1}_p{page + 1}.html"
                with open(fname, "w", encoding="utf-8") as f:
                    f.write(resp.text)
                log.info(f"  Debug HTML → {fname}")

            page_leads = self.parse_results(resp.text, query, start + 1)

            if not page_leads:
                # Auto-save HTML when results are empty (always helpful)
                fname = f"debug_empty_q{len(all_leads)}_p{page + 1}.html"
                with open(fname, "w", encoding="utf-8") as f:
                    f.write(resp.text)
                log.warning(
                    f"\n  No results on page {page + 1}.\n"
                    f"  HTML saved to: {fname}\n"
                    f"  Open this file in your browser to see what Google returned.\n"
                    f"  If it shows a CAPTCHA page, wait and retry.\n"
                    f"  If it shows real results, the parser needs updating.\n"
                )
                break

            all_leads.extend(page_leads)
            print(
                f"  {Fore.GREEN}OK{Style.RESET_ALL} Page {page + 1}: "
                f"{len(page_leads)} results (running total: {len(all_leads)})"
            )

            if page < self._cfg.pages_per_query - 1:
                sleep = random.uniform(*self._cfg.delay_between_pages)
                time.sleep(sleep)

        return all_leads


# ─────────────────────────────────────────────
#  CONTACT ENRICHER
# ─────────────────────────────────────────────
class ContactEnricher:
    EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
    PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-().]{6,}\d)")
    LINKEDIN_RE = re.compile(r"linkedin\.com/in/[A-Za-z0-9\-_%]+")

    CONTACT_SLUGS = [
        "contact", "contact-us", "contacts", "kontakt", "impressum",
        "about", "about-us", "team", "reach-us", "get-in-touch",
    ]

    def __init__(self, session, cfg):
        self._s = session
        self._cfg = cfg

    def _extract_contacts(self, html):
        text = BeautifulSoup(html, "lxml").get_text(" ")
        emails = list({
            e.lower() for e in self.EMAIL_RE.findall(text)
            if not e.endswith((".png", ".jpg", ".gif", ".svg", ".webp"))
            and "example" not in e and "noreply" not in e
        })
        phones = list({
            re.sub(r"\s+", " ", p).strip()
            for p in self.PHONE_RE.findall(text)
            if len(p.replace(" ", "")) >= 7
        })
        linkedin = list({
            f"https://www.{m}" for m in self.LINKEDIN_RE.findall(html)
        })
        return {"emails": emails, "phones": phones, "linkedin_profiles": linkedin}

    def _find_contact_url(self, base_url, html):
        soup = BeautifulSoup(html, "lxml")
        parsed_base = urlparse(base_url)
        for a in soup.find_all("a", href=True):
            if any(slug in a["href"].lower() for slug in self.CONTACT_SLUGS):
                href = a["href"]
                if href.startswith("http"):
                    return href
                return (
                    f"{parsed_base.scheme}://{parsed_base.netloc}"
                    f"/{href.lstrip('/')}"
                )
        return None

    def enrich(self, lead):
        try:
            resp = self._s.get(lead.url)
        except requests.RequestException:
            return lead

        html = resp.text
        contacts = self._extract_contacts(html)

        if not contacts["emails"]:
            contact_url = self._find_contact_url(lead.url, html)
            if contact_url:
                lead.contact_page_url = contact_url
                try:
                    time.sleep(random.uniform(*self._cfg.delay_between_enrichment))
                    cr = self._s.get(contact_url)
                    extra = self._extract_contacts(cr.text)
                    for k in ("emails", "phones", "linkedin_profiles"):
                        contacts[k] = list(set(contacts[k] + extra[k]))
                except requests.RequestException:
                    pass

        lead.emails = contacts["emails"]
        lead.phones = contacts["phones"]
        lead.linkedin_profiles = contacts["linkedin_profiles"]

        soup = BeautifulSoup(html, "lxml")
        t = soup.find("title")
        if t:
            lead.company_name = re.split(r"[|\-\u2013\u2014]", t.get_text(strip=True))[0].strip()

        return lead


# ─────────────────────────────────────────────
#  OUTPUT
# ─────────────────────────────────────────────
def save_csv(leads, path):
    if not leads:
        log.warning("No leads to save.")
        return
    fieldnames = list(leads[0].to_flat_dict().keys())
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for lead in leads:
            writer.writerow(lead.to_flat_dict())
    print(f"\n{Fore.YELLOW}Saved CSV:{Style.RESET_ALL} {path}  ({len(leads)} rows)")


def save_json(leads, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump([asdict(l) for l in leads], f, indent=2, ensure_ascii=False)
    print(f"{Fore.YELLOW}Saved JSON:{Style.RESET_ALL} {path}")


def push_to_google_sheets(leads, cfg):
    try:
        import gspread
        from google.oauth2.service_account import Credentials
    except ImportError:
        log.error("Install gspread + google-auth for Sheets export.")
        return
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(cfg.google_credentials_file, scopes=scopes)
    gc = gspread.authorize(creds)
    try:
        sh = gc.open(cfg.google_sheet_name)
        ws = sh.sheet1
    except Exception:
        sh = gc.create(cfg.google_sheet_name)
        ws = sh.sheet1
    if not leads:
        return
    headers = list(leads[0].to_flat_dict().keys())
    rows = [headers] + [list(l.to_flat_dict().values()) for l in leads]
    ws.clear()
    ws.update(rows)
    print(f"{Fore.YELLOW}Google Sheet updated:{Style.RESET_ALL} '{cfg.google_sheet_name}'")


def deduplicate(leads):
    seen = set()
    unique = []
    for lead in leads:
        if lead.domain not in seen:
            seen.add(lead.domain)
            unique.append(lead)
    removed = len(leads) - len(unique)
    if removed:
        print(f"Removed {removed} duplicate domains")
    return unique


# ─────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────
def main(cfg=CONFIG):
    print(
        f"\n{Fore.CYAN}{'=' * 60}\n"
        f"  SERP-to-Sheet Scraper  v2\n"
        f"{'=' * 60}{Style.RESET_ALL}\n"
        f"  Queries     : {len(cfg.queries)}\n"
        f"  Pages/query : {cfg.pages_per_query}\n"
        f"  Output      : {cfg.output_csv}\n"
        f"  Debug mode  : {'ON - HTML files will be saved' if cfg.debug else 'OFF'}\n"
    )

    sess = Session(cfg.proxies)
    scraper = GoogleSerpScraper(sess, cfg)
    enricher = ContactEnricher(sess, cfg)

    all_leads = []

    # Step 1: scrape SERPs
    for i, query in enumerate(cfg.queries):
        leads = scraper.scrape_query(query)
        all_leads.extend(leads)
        if i < len(cfg.queries) - 1:
            sleep = random.uniform(*cfg.delay_between_queries)
            print(f"  Waiting {sleep:.1f}s before next query…")
            time.sleep(sleep)

    all_leads = deduplicate(all_leads)
    print(f"\n{Fore.CYAN}Total unique domains found: {len(all_leads)}{Style.RESET_ALL}")

    if not all_leads:
        print(
            f"\n{Fore.RED}No leads found.{Style.RESET_ALL}\n"
            "A debug HTML file was saved automatically in the same folder.\n"
            "Open it in your browser to see what Google returned.\n\n"
            "Common causes:\n"
            "  1. Google showed a CAPTCHA  ->  wait 15-30 min and retry\n"
            "  2. Your IP is blocked       ->  use proxies\n"
            "  3. Query too restrictive    ->  simplify your query\n"
        )
        return []

    # Step 2: enrich contacts
    print(f"\n{Fore.CYAN}Enriching contact info from each website…{Style.RESET_ALL}\n")
    enriched = []
    for lead in tqdm(all_leads, desc="Enriching", unit="site"):
        enriched.append(enricher.enrich(lead))
        time.sleep(random.uniform(*cfg.delay_between_enrichment))

    # Step 3: stats
    with_email = sum(1 for l in enriched if l.emails)
    with_phone = sum(1 for l in enriched if l.phones)
    with_linkedin = sum(1 for l in enriched if l.linkedin_profiles)
    print(
        f"\n{Fore.GREEN}Results:{Style.RESET_ALL}\n"
        f"  Leads with email    : {with_email}/{len(enriched)}\n"
        f"  Leads with phone    : {with_phone}/{len(enriched)}\n"
        f"  Leads with LinkedIn : {with_linkedin}/{len(enriched)}\n"
    )

    # Step 4: save
    save_csv(enriched, cfg.output_csv)
    save_json(enriched, cfg.output_json)

    if cfg.google_sheets_enabled:
        push_to_google_sheets(enriched, cfg)

    return enriched


# ─────────────────────────────────────────────
#  CLI
# ─────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="SERP-to-Sheet Scraper v2")
    parser.add_argument("--query", "-q", action="append", dest="queries",
                        help="Search query (repeat for multiple queries)")
    parser.add_argument("--pages", "-p", type=int, default=CONFIG.pages_per_query,
                        help="Pages per query (default: 10)")
    parser.add_argument("--output", "-o", default=CONFIG.output_csv,
                        help="Output CSV filename")
    parser.add_argument("--sheets", action="store_true",
                        help="Push to Google Sheets")
    parser.add_argument("--proxy", action="append", dest="proxies",
                        help="Proxy URL (repeat for multiple)")
    parser.add_argument("--debug", action="store_true",
                        help="Save raw Google HTML files for inspection")
    args = parser.parse_args()

    if args.queries:
        CONFIG.queries = args.queries
    CONFIG.pages_per_query = args.pages
    CONFIG.output_csv = args.output
    CONFIG.google_sheets_enabled = args.sheets
    CONFIG.debug = args.debug
    if args.proxies:
        CONFIG.proxies = args.proxies

    main(CONFIG)