Here's a detailed walkthrough of every part of the script.

1. Installation
First, make sure you have Python 3.10+ installed, then install all dependencies:
bashpip install requests beautifulsoup4 lxml fake-useragent gspread google-auth tqdm colorama

2. Configure Your Queries (inside the script)
Open serp_scraper.py and find the Config dataclass near the top. Edit the queries list:
pythonqueries: list[str] = field(default_factory=lambda: [
    '"wheel hub bearing" "distributor" Germany -site:china.com',
    '"auto parts" "importer" "wholesale" Germany',
    '"bearing supplier" "distributor" site:.de',
])
```

**Query syntax tips:**
| Operator | Example | Meaning |
|---|---|---|
| `"exact phrase"` | `"wheel hub bearing"` | Must contain this exact phrase |
| `+keyword` | `+distributor` | Must include this word |
| `-site:domain.com` | `-site:china.com` | Exclude results from this site |
| `site:.de` | `site:.de` | Only German (.de) domains |
| `OR` | `importer OR wholesaler` | Either word |

**Example real queries:**
```
'"auto parts" "distributor" Germany -alibaba.com -amazon.com'
'"bearing importer" contact site:.de OR site:.at'
'"wholesale auto parts" "email" Germany'

3. Tune the Scraping Settings
Still inside Config, adjust these:
pythonresults_per_query: int = 100     # How many URLs to collect per query
pages_per_query: int = 10        # 10 pages × 10 results = 100 URLs

delay_between_pages: tuple = (3, 7)      # Seconds between page requests
delay_between_queries: tuple = (8, 15)   # Seconds between different queries
delay_between_enrichment: tuple = (1, 3) # Seconds between visiting each site

⚠️ Don't set delays too low. Google will show a CAPTCHA or block your IP if you hit it too fast. Keep page delays at minimum 3–5 seconds.


4. Run It — Basic
bashpython serp_scraper.py
This runs with the default queries inside the script and saves two output files:

leads.csv — spreadsheet-ready, one row per company
leads.json — full structured data


5. Run It — Via Command Line (no editing needed)
You can override everything from the terminal:
bash# Single custom query
python serp_scraper.py --query '"auto parts" importer Germany'

# Multiple queries at once
python serp_scraper.py \
  --query '"wheel hub bearing" distributor Germany' \
  --query '"brake pads" wholesale site:.de' \
  --query '"car parts importer" contact Germany'

# Control how many pages to scrape (1 page = 10 results)
python serp_scraper.py --query '"auto parts" Germany' --pages 5

# Custom output filename
python serp_scraper.py --query '"auto parts" Germany' --output germany_leads.csv

6. Understanding the Output CSV
Each row in leads.csv represents one company. Here are the columns:
ColumnWhat it containsqueryWhich search query found this leadrankPosition in Google results (1 = top)urlThe exact URL founddomainClean domain, e.g. autoparts-gmbh.detitleGoogle's page title for the resultsnippetGoogle's description snippetcompany_nameGuessed from the page <title> tagemailsAll emails found, semicolon-separatedphonesAll phone numbers foundlinkedin_profilesLinkedIn /in/ profile URLscontact_page_urlThe contact/impressum page it visitedscraped_atTimestamp (UTC)

7. Add Proxies (if Google blocks you)
If you start getting blocked (script says "CAPTCHA detected"), add proxies:
Option A — in the script:
pythonproxies: list[str] = field(default_factory=lambda: [
    "http://user:pass@proxy1.example.com:8080",
    "http://user:pass@proxy2.example.com:8080",
])
Option B — via CLI:
bashpython serp_scraper.py \
  --query '"auto parts" Germany' \
  --proxy "http://user:pass@proxy1:8080" \
  --proxy "http://user:pass@proxy2:8080"
Good proxy sources: Webshare, Oxylabs, Bright Data, or any residential proxy service.

8. Enable Google Sheets Export (optional)
This requires a one-time Google Cloud setup:
Step 1 — Go to console.cloud.google.com, create a project, enable the Google Sheets API and Google Drive API.
Step 2 — Create a Service Account, download its JSON key, rename it credentials.json, and place it in the same folder as the script.
Step 3 — Run with the --sheets flag:
bashpython serp_scraper.py --query '"auto parts" Germany' --sheets
The script will create (or overwrite) a Google Sheet named "SERP Leads" in your Drive automatically. To change the sheet name, edit this line in Config:
pythongoogle_sheet_name: str = "SERP Leads"
```

---

## 9. Check the Log File

Every run writes detailed logs to `serp_scraper.log` in the same folder:
```
2025-01-15 10:23:01 [INFO] Page 1 → https://www.google.com/search?q=...
2025-01-15 10:23:08 [INFO] Page 2 → https://www.google.com/search?q=...
2025-01-15 10:23:15 [WARNING] Request failed for https://broken-site.de: timeout
This is useful for debugging failed requests or slow sites.

10. Full Real-World Example
Here's a complete command to find German auto parts distributors, scrape 3 pages (30 results), save to a custom file, and push to Sheets:
bashpython serp_scraper.py \
  --query '"auto parts" "distributor" Germany -alibaba.com' \
  --query '"Kfz Teile" Grosshandel Kontakt' \
  --query '"car parts importer" site:.de' \
  --pages 3 \
  --output german_distributors.csv \
  --proxy "http://user:pass@yourproxy:8080" \
  --sheets
After it finishes, german_distributors.csv will have columns for domain, company name, emails, phones, and LinkedIn — ready to paste into your outreach tool or CRM.


Great specific example. Here's exactly what to type:

The Query to Use
pythonqueries: list[str] = field(default_factory=lambda: [
    '"wheel hub bearing" "distributor" Dubai',
    '"wheel hub bearing" "supplier" UAE',
    '"wheel hub bearing" "wholesaler" "United Arab Emirates"',
])
Or via command line (no editing the script needed):
bashpython serp_scraper.py \
  --query '"wheel hub bearing" "distributor" Dubai' \
  --query '"wheel hub bearing" "supplier" UAE' \
  --query '"wheel hub bearing" "wholesaler" "United Arab Emirates"'
```

---

## What Each Part Does
```
"wheel hub bearing"   →  exact product name (quotes force exact match)
"distributor"         →  the role you want (distributor / supplier / wholesaler)
Dubai                 →  the location (no quotes needed for single words)

Smarter Variations to Add
To get even better results, add these extra queries targeting Dubai-specific signals:
bash# Target .ae domains (UAE country domains)
--query '"wheel hub bearing" site:.ae'

# Target companies with contact info visible
--query '"wheel hub bearing" distributor Dubai "email" OR "contact us"'

# Exclude big marketplaces you don't want
--query '"wheel hub bearing" distributor Dubai -alibaba.com -amazon.com -made-in-china.com'

# Arabic business directories
--query '"wheel hub bearing" Dubai "spare parts" OR "auto parts"'

Recommended Full Command for Dubai
Copy-paste this exactly:
bashpython serp_scraper.py \
  --query '"wheel hub bearing" "distributor" Dubai -alibaba.com -amazon.com' \
  --query '"wheel hub bearing" supplier UAE site:.ae' \
  --query '"wheel hub bearing" wholesaler "United Arab Emirates" contact' \
  --pages 5 \
  --output dubai_wheel_hub_leads.csv
This will:

Run 3 queries × 5 pages = up to 150 results
Automatically visit each company's website
Extract emails, phone numbers, LinkedIn profiles
Save everything to dubai_wheel_hub_leads.csv


What the Output Will Look Like
domaincompany_nameemailsphonesalfarooqauto.aeAl Farooq Auto Partsinfo@alfarooqauto.ae+971 4 123 4567gulfspareparts.comGulf Spare Parts LLCsales@gulfspareparts.com+971 50 987 6543
That's it — ready to use for outreach.