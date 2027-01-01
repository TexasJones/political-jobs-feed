import re
import json
import html
from html.parser import HTMLParser
import logging
import time
import hashlib
import os
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET

from datetime import date, datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from xml.dom import minidom

# ─────────────────────────────────────────────
# Config
# ─────────────────────────────────────────────

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger(__name__)

BASE_URL = "https://jobs.thepolly.co"

# Hiring Pulse — see section near the bottom of this file for the logic.
# HISTORY_FILE accumulates one snapshot per day (rolling window); PULSE_FILE
# is the small derived output the newsletter pipeline actually reads.
HISTORY_FILE = "job_history.json"
PULSE_FILE = "hiring_pulse.json"
HISTORY_RETENTION_DAYS = 35  # comfortably more than the 7-day comparison window


BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# ─────────────────────────────────────────────
# Sources — only confirmed working boards
# ─────────────────────────────────────────────

GREENHOUSE_BOARDS = [
    # Civil rights & advocacy
    "aclu",
    "southernpovertylawcenter",
    "democracyforward",
    "humanrightswatch",
    # Political communications & campaigns
    "moveonorg",
    "gmmb",
    "berlinrosen",
    "industriouslabs",          # Climate policy campaigns
    # Public affairs firms
    "hillandknowlton",          # Hill & Knowlton
    "civitaspublicaffairs",     # Civitas Public Affairs — Orchestra company; confirmed separate
                                 # board from the shared Orchestra listing (same situation as
                                 # BerlinRosen). Added to GREENHOUSE_NETWORK_GROUPS below.
                                 # IMPORTANT: must stay listed BEFORE "orchestra" below, same as
                                 # berlinrosen above -- the network dedup keeps whichever board
                                 # is scraped FIRST for a given (title, location) match, so this
                                 # ordering is what makes the specific brand name win over
                                 # Orchestra's shared re-listing, not the other way around. This
                                 # was previously listed AFTER "orchestra", which meant Orchestra's
                                 # generic listing silently won the dedup instead -- the opposite
                                 # of the intended behavior.
    "glenechogroup",            # Glen Echo Group — Orchestra company; confirmed separate board,
                                 # same situation as BerlinRosen/Civitas. Same ordering requirement
                                 # as civitaspublicaffairs above -- must stay before "orchestra".
    "orchestra",                # Orchestra (BerlinRosen, Civitas Public Affairs, Glen Echo Group)
    "voxglobal",                # VOX Global — bipartisan public affairs, Omnicom
    "ketchumuscareers",         # Ketchum US — corporate reputation, earned media, public affairs
    "webershandwick",           # Weber Shandwick — includes Powell Tate public affairs unit
    "fleishmanhillard",         # FleishmanHillard — global PR/public affairs, Omnicom
    "bursonglobalcareers",      # Burson (WPP) — global PR/public affairs; US-only via
                                 # GREENHOUSE_US_ONLY_BOARDS given heavy international
                                 # presence. NOTE: distinct from "bursonglobal", which is
                                 # Burson's separate German-market board -- do not confuse
                                 # the two slugs if revisiting this later.
    "porternovelli",            # Porter Novelli — CONFIRMED (2026-09-20): the board is live
                                 # but merger with FleishmanHillard is already complete ("one
                                 # integrated agency under the FleishmanHillard banner") and
                                 # it currently lists zero openings -- new hiring appears to
                                 # route through fleishmanhillard's board instead. Left in the
                                 # list since scraping an empty board is harmless (0 jobs, no
                                 # errors), in case roles reappear here during the transition.
                                 # Safe to remove later if it stays empty long-term or starts
                                 # redirecting/erroring.
    "golin",                    # Golin — PR/public affairs, IPG/Omnicom-adjacent. Public
                                 # careers site is on the legacy boards.greenhouse.io domain,
                                 # but the boards-api.greenhouse.io API endpoint pattern is
                                 # the same regardless of which public domain a board uses.
    # Political data & analytics
    "civisanalytics",           # Civis Analytics
    "bluelabsanalyticsinc",     # BlueLabs — political/advocacy data science & analytics
    # Political media
    "axios",
    "semafor",
    "voxmedia",                 # Vox Media
    # Policy think tanks & advocacy — added, confirmed live via job-boards.greenhouse.io
    "reproductivefreedomforall",  # Reproductive Freedom for All (formerly NARAL Pro-Choice America)
    "stateaffairs",              # State Affairs — state-level political/statehouse journalism
                                  # (Statehouse Reporter, Managing Editor roles across AZ, IN, NC,
                                  # CA and others). Confirmed live; fills a real gap national
                                  # outlets don't cover -- state and local political reporting.
    # Civic tech
    "inkhousehq",                # InkHouse — PR agency (Waltham MA HQ, offices in SF/NYC/Seattle/
                                  # San Diego); confirmed live, 4 openings as of 2026-10-08. Not
                                  # DC-specific but added per explicit request.
    "purplestrategies",          # Purple Strategies — bipartisan comms firm; confirmed live,
                                  # 4 openings as of 2026-10-08. NOTE: the boards-api.greenhouse.io
                                  # JSON endpoint returned only 2 jobs when spot-checked, while the
                                  # public job-boards.greenhouse.io page showed 4 -- a brief
                                  # API/page sync lag was observed during verification, not a
                                  # config error. If this board looks under-counted in production,
                                  # that's the likely cause, not a broken slug.
    "vaynerx",                   # VaynerX — Gary Vaynerchuk's media holding company; confirmed
                                  # live, 1 opening as of 2026-10-08.
    "mbooth",                    # M Booth — PR agency (health/consumer focus); confirmed live,
                                  # 29 openings as of 2026-10-08.
    "codeforamerica",           # Code for America — checked 2026-11-30; low volume, remote US
]

GREENHOUSE_NAMES = {
    "aclu": "ACLU",
    "southernpovertylawcenter": "Southern Poverty Law Center",
    "democracyforward": "Democracy Forward",
    "humanrightswatch": "Human Rights Watch",
    "moveonorg": "MoveOn.org",
    "gmmb": "GMMB",
    "berlinrosen": "BerlinRosen",
    "industriouslabs": "Industrious Labs",
    "hillandknowlton": "Hill & Knowlton",
    "orchestra": "Orchestra",
    "civitaspublicaffairs": "Civitas Public Affairs",
    "glenechogroup": "Glen Echo Group",
    "voxglobal": "VOX Global",
    "ketchumuscareers": "Ketchum",
    "webershandwick": "Weber Shandwick",
    "fleishmanhillard": "FleishmanHillard",
    "bursonglobalcareers": "Burson",
    "porternovelli": "Porter Novelli",
    "golin": "Golin",
    "civisanalytics": "Civis Analytics",
    "bluelabsanalyticsinc": "BlueLabs",
    "axios": "Axios",
    "semafor": "Semafor",
    "voxmedia": "Vox Media",
    "reproductivefreedomforall": "Reproductive Freedom for All",
    "stateaffairs": "State Affairs",
    "inkhousehq": "InkHouse",
    "purplestrategies": "Purple Strategies",
    "vaynerx": "VaynerX",
    "mbooth": "M Booth",
    "codeforamerica": "Code for America",
}

LEVER_COMPANIES = [
    # Progressive political orgs
    "emilyslist",               # EMILY's List — confirmed working
    # Public affairs & comms firms
    "globalstrategygroup",      # Global Strategy Group — confirmed working
    # Political media & policy journalism
    "fiscalnote",                # FiscalNote / CQ Roll Call — confirmed working
    "thefp",                    # The Free Press — confirmed working
    "nationaljournal",           # National Journal — DC political intelligence brand (Hotline,
                                  # National Journal Daily); confirmed working. Board also carries
                                  # roles for Gravity Research, a sister brand under the same
                                  # company doing corporate reputational-risk research — those
                                  # will come through in the same feed alongside editorial/policy
                                  # roles, since there's no separate board to split them out.
    # Environmental advocacy
    "sierraclub",                # Sierra Club — board exists (0 jobs currently)
    # AI policy, safety & governance
    "aisafety",                 # Center for AI Safety — confirmed working; also covers
                                 # policy engagement via their DC sister org, Center for
                                 # AI Safety Action Fund. Board mixes policy roles with
                                 # general org-ops roles — watch first run for noise.
    # Policy/advocacy umbrella orgs — added, confirmed live via jobs.lever.co
    "standtogether",             # Stand Together (Americans for Prosperity, etc.) — large,
                                  # active board; heavy on Government Affairs, Electoral
                                  # Strategy, and Regional Field Manager roles. No filter
                                  # needed — confirmed clean on inspection.
    "proof",                     # Proof — identity-verification tech co. with an active
                                  # Government Affairs & Public Policy team. Unlike
                                  # standtogether, most of this board is unrelated
                                  # tech/legal/privacy roles, so it's gated by
                                  # LEVER_REQUIRE_POLICY_KEYWORD_COMPANIES below, same
                                  # pattern as ASHBY_REQUIRE_POLICY_KEYWORD_BOARDS.
    "MissionWired",              # MissionWired — progressive digital fundraising agency.
                                  # NOTE: slug is case-sensitive -- "MissionWired" works,
                                  # "missionwired" (lowercase) 404s. Confirmed live, 6
                                  # postings as of 2026-10-08, most of them "Resume Pool"
                                  # rolling listings (e.g. "Resume Pool: Product and
                                  # Engineering") rather than single named roles -- expect
                                  # that framing to show up as-is in the feed.
    "commoncause",              # Common Cause — checked 2026-11-30; state and legislative roles
    "ppfa",                     # Planned Parenthood — checked 2026-11-30; mostly back-office
                                  # roles, so gated by LEVER_REQUIRE_TITLE_KEYWORDS below.
]

LEVER_NAMES = {
    "emilyslist": "EMILY's List",
    "globalstrategygroup": "Global Strategy Group",
    "fiscalnote": "FiscalNote",
    "thefp": "The Free Press",
    "sierraclub": "Sierra Club",
    "aisafety": "Center for AI Safety",
    "MissionWired": "MissionWired",
    "standtogether": "Stand Together",
    "proof": "Proof",
    "commoncause": "Common Cause",
    "ppfa": "Planned Parenthood",
}

# Some Lever boards belong to companies large enough that most of their
# postings are unrelated to public affairs (general tech/legal/ops roles).
# Unlike GREENHOUSE_US_ONLY_BOARDS (which filters by geography), this filters
# by subject: boards listed here are included only if the title or
# description actually names a policy/advocacy/public-affairs focus. Same
# pattern as ASHBY_REQUIRE_POLICY_KEYWORD_BOARDS, applied to Lever.
LEVER_REQUIRE_POLICY_KEYWORD_COMPANIES = {
    "proof",
}

# Stricter gate: the TITLE itself must contain one of these terms. Used
# where nearly every description mentions policy/advocacy (so the keyword
# gate above would filter little) but most roles are fundraising, finance,
# HR or IT. The global title blocklist still applies on top of this.
LEVER_REQUIRE_TITLE_KEYWORDS = {
    "ppfa": (
        "advocacy", "policy", "political", "campaign", "government",
        "legislative", "public affairs", "communications", "organizer",
        "organizing",
    ),
}

# Some Greenhouse boards belong to holding companies that re-list their
# subsidiaries' own postings on a shared board — e.g. Orchestra's board
# covers BerlinRosen, Civitas Public Affairs, and Glen Echo Group, but
# BerlinRosen also has its own separate confirmed-working board. Scraping
# both surfaces the exact same job twice under two different company
# names, which the normal seen{} dedup (keyed on source-company-raw_id)
# doesn't catch since both the company label and raw ID differ.
#
# GREENHOUSE_NETWORK_GROUPS scopes a secondary dedup to just these known
# groups — keyed on (network, normalized title, normalized location) —
# rather than deduping globally by title+location, which would risk
# false-collapsing two unrelated firms that happen to post similarly
# titled roles in the same city.
GREENHOUSE_NETWORK_GROUPS = {
    "orchestra_network": {"orchestra", "berlinrosen", "civitaspublicaffairs", "glenechogroup"},
}

# Some Greenhouse boards cover multiple offices/countries, but we only want
# the US public affairs practice out of them (e.g. Weber Shandwick's board
# includes their German offices' generic healthcare/pharma PR postings,
# which aren't public affairs and aren't US-based). Boards listed here get
# filtered down to US-only postings via is_us_posting() below.
GREENHOUSE_US_ONLY_BOARDS = {
    "webershandwick",
    "bursonglobalcareers",   # Burson — global agency (WPP), heavy non-US presence
                              # (Toronto, London, Paris, Mexico City, and more); US
                              # public affairs practice only.
}

# Signals that a Greenhouse posting is from a non-US office — checked
# against both location and title. Originally scoped just to Weber
# Shandwick's German-market postings (which are consistently titled in
# German -- Werkstudent, Berater, m/w/d -- even when the location field
# itself is sparse), broadened when Burson was added since it's a truly
# global agency with real offices across Canada, the UK, continental
# Europe, Latin America, and Asia-Pacific. Matched with word-boundary
# regex in is_us_posting(), not plain substring matching.
#
# IMPORTANT: word-boundary matching only prevents a signal from matching
# *inside* an unrelated word (e.g. "paris" inside "parisian") -- it does
# NOT prevent a signal from colliding with a real US place name that
# happens to share the same word, since "Paris" is a whole word in both
# "Paris, France" and "Paris, TX". Verified this the hard way while
# testing this change (Paris TX, Warsaw IN, and Sydney, NS -- Nova
# Scotia -- all false-positived as non-US under an earlier draft of this
# list that included bare city names). So this list deliberately favors
# country names, which Greenhouse location strings for real international
# offices consistently include, over single-word city names that double
# as common US town names (Paris, Warsaw, London, Dublin, Rome, Vienna,
# Athens, Milan, Geneva, Amsterdam, Melbourne, Sydney, Stockholm, Madrid,
# Cairo, Lima, Berlin, Cologne/Köln, Frankfurt, Hamburg, Stuttgart are all
# real, if usually small, US towns too). The pre-existing German city
# names below predate this change and were left as-is -- they carry the
# same theoretical collision risk but are unchanged from what was already
# in production for Weber Shandwick.
NON_US_OFFICE_SIGNALS = [
    # Germany (Weber Shandwick) — pre-existing list, left as-is
    "germany", "deutschland", "berlin", "münchen", "munich", "frankfurt",
    "hamburg", "köln", "cologne", "düsseldorf", "stuttgart",
    "werkstudent", "berater", "m/w/d", "m/w/div", "praktikant",
    # Canada — country name only; "toronto"/"vancouver"/"ottawa" etc.
    # dropped since Vancouver, WA and Ottawa, IL/KS are real US places.
    "canada",
    # UK & Ireland — country name only; "london"/"dublin" etc. dropped
    # (London, KY/OH and Dublin, OH/GA are real US places).
    "united kingdom",
    # France — country name only; "paris" dropped (Paris, TX/KY/ME/IL
    # are real US places -- this is the exact collision caught in testing).
    "france",
    # Other Europe — country names only; ambiguous cities (Madrid IA,
    # Milan MI/OH/TN, Rome GA/NY, Amsterdam NY, Geneva NY/IL, Warsaw
    # IN/NY, Stockholm ME/WI) dropped.
    "spain", "italy", "netherlands", "belgium", "switzerland", "sweden",
    "poland",
    # Latin America — country names plus unambiguous multi-word/accented
    # city forms that don't collide with US place names.
    "mexico", "méxico", "ciudad de méxico", "mexico city", "brazil",
    "brasil", "são paulo", "sao paulo", "buenos aires", "argentina",
    "colombia", "bogotá",
    # Asia-Pacific & Middle East — country names plus cities with no
    # real US namesake; "sydney" and "melbourne" dropped (both are real,
    # if small, US place names too).
    "singapore", "hong kong", "china", "beijing", "shanghai", "japan",
    "tokyo", "india", "mumbai", "bengaluru", "bangalore",
    "australia", "uae", "dubai", "abu dhabi",
    "south africa", "johannesburg",
]


def is_us_posting(location: str, title: str) -> bool:
    text = f"{location} {title}".lower()
    # Word-boundary regex, not plain substring matching (same pattern as
    # guess_location_limit() below). Plain substring matching is a false-
    # positive risk once boards with genuine international offices are in
    # play -- e.g. "koln"/"cologne" as bare substrings would be fine here
    # since they're unlikely city-name collisions, but short/generic
    # signals risk matching inside unrelated US place names or words
    # (this bit us in principle once Burson/Porter Novelli/Golin -- with
    # real Paris, London, Toronto, Mexico City offices -- were added
    # below; "berater" or "m/w/d" are safe as-is, but the discipline is
    # to always match on whole words/phrases, not raw substrings).
    return not any(
        re.search(rf"\b{re.escape(signal)}\b", text) for signal in NON_US_OFFICE_SIGNALS
    )


# Ashby — public Job Board Posting API, no auth required.
# Find a company's board slug from its public careers URL:
#   https://jobs.ashbyhq.com/{slug}
ASHBY_BOARDS = [
    "bantamcommunications",   # Bantam Communications — energy/advocacy public affairs campaigns
    "morningconsult",         # Morning Consult — DC polling/decision intelligence for advocacy & policy clients
]

ASHBY_NAMES = {
    "bantamcommunications": "Bantam Communications",
    "morningconsult": "Morning Consult",
}

# Some Ashby boards belong to companies large enough that most of their
# postings are generic commercial roles (sales, account management,
# customer success) unrelated to public affairs — Morning Consult's board
# covers their whole commercial org, not just the DC advocacy/policy team.
# Unlike the Weber Shandwick case, there's no reliable exclusion keyword
# here (the qualifying posting itself is titled "Lead Account Director,
# Advocacy and Public Affairs" — blocking "account director" would remove
# the very job that justified adding the board). So instead of excluding
# on a keyword, boards listed here are included only if the title or
# description actually names a policy/advocacy/public-affairs focus.
ASHBY_REQUIRE_POLICY_KEYWORD_BOARDS = {
    "morningconsult",
}

POLICY_KEYWORD_SIGNALS = [
    "public affairs", "policy", "advocacy", "political",
    "government affairs", "government relations", "legislative", "lobbying",
]


def has_policy_signal(title: str, desc: str = "") -> bool:
    text = f"{title} {desc}".lower()
    return any(signal in text for signal in POLICY_KEYWORD_SIGNALS)

# Rippling — public Job Board API, no auth required.
# Find a company's board slug from its public careers URL:
#   https://ats.rippling.com/{slug}/jobs
RIPPLING_BOARDS = [
    "indivisible-project-careers",   # Indivisible — confirmed working
]

RIPPLING_NAMES = {
    "indivisible-project-careers": "Indivisible",
}

# Workable — public API
WORKABLE_COMPANIES = [
    "fp1-strategies",                  # FP1 Strategies — political campaigns, PLUS Communications
    "bully-pulpit-international-1",    # Bully Pulpit International — public affairs, digital, research.
                                        # Board covers DC/NY/Chicago/LA/SF plus international offices
                                        # (Berlin, Brussels, London, Oslo, Zürich) and general agency
                                        # roles alongside public affairs work — watch first run for
                                        # non-US postings slipping through (no Workable-side country
                                        # filter exists yet, unlike GREENHOUSE_US_ONLY_BOARDS).
    "movement-labs",                   # Movement Labs — progressive digital/data/field incubator and
                                        # consulting firm; spans digital, field/campaign, and grassroots.
    "middle-seat",                     # Middle Seat — progressive digital agency; confirmed live,
                                        # 10 openings as of 2026-10-08.
]

WORKABLE_NAMES = {
    "fp1-strategies": "FP1 Strategies",
    "bully-pulpit-international-1": "Bully Pulpit International",
    "movement-labs": "Movement Labs",
    "middle-seat": "Middle Seat",
}

WORKDAY_COMPANIES = [
    {
        # Note: slug must match the PATH in the Workday URL exactly (case-sensitive)
        # Politico URL: politico.wd108.myworkdayjobs.com/POLITICO
        "slug": "POLITICO",
        "host": "politico.wd108.myworkdayjobs.com",
        "name": "Politico",
    },
]

# ClearCompany / HRMDirect — public RSS feed, no auth.
#
# IMPORTANT: the bare feed URL (.../employment/rss.php) can silently return
# zero items even for an employer with real open postings — confirmed
# against a live account during research. The feed only returns results
# with search params attached, so fetch_hrmdirect() always requests
# rss.php?search=true&dept=-1, never the bare path.
HRMDIRECT_COMPANIES = [
    "aspeninstitute",  # The Aspen Institute — confirmed working, 16 openings as of research
    "lcv",             # League of Conservation Voters — confirmed working, 0 openings as of research
]

HRMDIRECT_NAMES = {
    "aspeninstitute": "The Aspen Institute",
    "lcv": "League of Conservation Voters",
}

# ─────────────────────────────────────────────
# Company logos
#
# COMPANY_DOMAINS is a curated, spot-checked company-name -> domain map,
# keyed on the same display name already assigned to each job
# (GREENHOUSE_NAMES, LEVER_NAMES, etc). It's currently UNUSED by
# get_company_logo() below -- it used to feed a Clearbit logo lookup
# (https://logo.clearbit.com/{domain}), but that free API was permanently
# shut down 2025-12-08, so the lookup is disabled and get_company_logo()
# returns "" for everything not in COMPANY_LOGO_OVERRIDES. Kept in place
# (not deleted) since it's still the right input if a replacement logo
# provider gets wired in later -- see the note in get_company_logo().
#
# Verify domains before trusting them for that future use — a few here
# are best-guesses and should be spot-checked against each company's real
# site.
# ─────────────────────────────────────────────

COMPANY_DOMAINS = {
    "ACLU": "aclu.org",
    "Southern Poverty Law Center": "splcenter.org",
    "Democracy Forward": "democracyforward.org",
    "Human Rights Watch": "hrw.org",
    "MoveOn.org": "moveon.org",
    "GMMB": "gmmb.com",
    "BerlinRosen": "berlinrosen.com",
    "Industrious Labs": "industriouslabs.org",
    "Hill & Knowlton": "hillandknowlton.com",
    "Orchestra": "orchestra.co",
    "Civitas Public Affairs": "civitaspublicaffairs.com",
    "Glen Echo Group": "glenechogroup.com",
    "VOX Global": "voxglobal.com",
    "Ketchum": "ketchum.com",
    "Weber Shandwick": "webershandwick.com",
    "FleishmanHillard": "fleishmanhillard.com",
    "Burson": "bursonglobal.com",
    "Porter Novelli": "porternovelli.com",
    "Golin": "golin.com",
    "Civis Analytics": "civisanalytics.com",
    "BlueLabs": "bluelabs.com",
    "Axios": "axios.com",
    "Semafor": "semafor.com",
    "Vox Media": "voxmedia.com",
    "EMILY's List": "emilyslist.org",
    "Democratic National Committee": "democrats.org",
    "Global Strategy Group": "globalstrategygroup.com",
    "FiscalNote": "fiscalnote.com",
    "The Free Press": "thefp.com",
    "Sierra Club": "sierraclub.org",
    "Bantam Communications": "bantamcommunications.com",
    "Morning Consult": "morningconsult.com",
    "Indivisible": "indivisible.org",
    "FP1 Strategies": "fp1strategies.com",
    "Bully Pulpit International": "bpigroup.com",
    "Center for AI Safety": "safe.ai",
    "Movement Labs": "movementlabs.com",
    "Politico": "politico.com",
    "CapitolWorks": "capitolworks.com",
    "Center for American Progress": "americanprogress.org",
    "Reproductive Freedom for All": "reproductivefreedomforall.org",
    "State Affairs": "stateaffairs.com",
    "Stand Together": "standtogether.org",
    "Code for America": "codeforamerica.org",
    "Common Cause": "commoncause.org",
    "Planned Parenthood": "plannedparenthood.org",
    # Unverified guess — Proof's site is proof.com but this hasn't been
    # spot-checked against the real logo the way the others above have.
    # Confirm on first appearance in Job Boardly and correct via
    # COMPANY_LOGO_OVERRIDES below if wrong.
    "Proof": "proof.com",
}

# Manual overrides for companies where a self-hosted or otherwise
# known-working logo URL is preferred (e.g. hosted on GitHub Pages
# alongside feed.xml, same pattern as the OG image). Anything set here
# wins over the (currently disabled) domain lookup in get_company_logo() --
# see the note there for why the domain lookup is off.
COMPANY_LOGO_OVERRIDES = {
    # "CapitolWorks": "https://texasjones.github.io/political-jobs-feed/assets/capitolworks-logo.png",
}


def get_company_logo(company: str) -> str:
    if company in COMPANY_LOGO_OVERRIDES:
        return COMPANY_LOGO_OVERRIDES[company]

    # Domain-based lookup via Clearbit's free Logo API is disabled.
    # Clearbit shut that service down permanently on 2025-12-08 (per
    # HubSpot's own changelog: "requests to logo.clearbit.com will fail
    # to connect and no logos will be returned") -- every URL this used
    # to build (https://logo.clearbit.com/{domain}) has been dead since
    # then. It went unnoticed for months because logo_url was fetched by
    # Polly Brief's jobs_snapshot.py but never actually rendered; once
    # the 2026-09 Polly Brief redesign wired it into an <img> tag, every
    # job card started showing a blank box instead of a logo (a broken
    # image with empty alt text renders as nothing in most email
    # clients, not a visible broken-image icon).
    #
    # Returning "" here means add_job()/the feed simply omits logo_url,
    # and Polly Brief's template.py _featured_job_block() already falls
    # back cleanly to a colored initial letter in that case -- so job
    # cards stay clean with no dependency on a third-party logo service.
    # COMPANY_DOMAINS above is kept as-is (not deleted) since it's a
    # curated, spot-checked company->domain map that's still useful if a
    # replacement logo provider (e.g. logo.dev, Clearbit's suggested
    # successor, which needs a free API token) gets wired in later --
    # that would just mean building the new provider's URL from the same
    # domain here instead of returning "".
    return ""


# ─────────────────────────────────────────────
# Title blocklist — applies to ALL sources
# Split into substring and whole-word patterns
# to avoid false positives on legit public affairs titles
# ─────────────────────────────────────────────

TITLE_BLOCKLIST_SUBSTRING = [
    # IT / Engineering
    "engineer", "developer", "software", "devops", "sysadmin",
    "cyber", "security operations", "endpoint", "network admin",
    "data scientist", "machine learning", "cloud architect",
    "information security", "information technology",
    "technical project manager", "technical program manager",
    "enterprise applications", "applications integration",
    "chief technology", "full stack", "fullstack", "it support",
    # Product / Program management
    "product manager", "program manager",
    # Finance / Accounting
    "accountant", "controller", "bookkeeper",
    "accounts payable", "accounts receivable", "payroll",
    "tax analyst", "reinsurance", "actuar", "cash application",
    "remittance", "commission processing",
    "total rewards", "director, accounting", "director of accounting",
    # HR / People Ops
    "human resources", "talent acquisition", "recruiter", "hris",
    "hr generalist", "hr manager", "hr coordinator", "hr business partner",
    "benefits administrator", "learning & development",
    "learning and development", "people and culture", "chief people",
    "compensation", "organizational effectiveness",
    # Fundraising / Development (nonprofit back-office)
    "stewardship", "major gifts", "annual fund", "development associate",
    # Legal (non-policy)
    "paralegal", "legal counsel", "general counsel", "staff attorney",
    "staff counsel", "oversight counsel",
    "legal director", "legal advisor", "chief legal", "deputy legal",
    "supervising attorney",
    # Design / Creative (non-comms)
    "graphic design", "graphic designer", "visual design",
    # Facilities / Operations / Security
    "facilities", "construction", "maintenance", "custodial",
    "office manager", "executive assistant", "confidential assistant",
    "chief operating", "protective services", "protective security",
    "director of security",
    # Sales / Customer service
    "customer service", "claims adjuster", "dealer performance",
    "district sales", "district manager", "vehicle protection",
    "sales specialist", "sales training", "call center",
    "contract processing", "sales manager", "client partnerships",
    "client success", "client engagement",
    # Admin / catch-alls
    "business analyst", "future opportunities", "general interest",
    "fellowship sponsorship", "karpatkin",
    "affiliate strategic",
    # Standing "talent pipeline" postings — evergreen, always-open
    # submission forms (not a real, individual open role), the same
    # underlying thing "future opportunities"/"general interest" above
    # already catch under different wording. These are also the direct
    # cause of the very oldest-looking postings on the board: because
    # they're meant to stay open indefinitely, their real creation date
    # (which date_posted correctly reflects) can be years old — e.g. an
    # "EMILYs List Job Bank" posting and a Stand Together "Join our
    # Talent Community" posting were found sitting at 2064 and 1163 days
    # old respectively, both via Lever's createdAt, which is accurate for
    # what it is, just not a "job" in the sense this board means.
    "job bank", "talent community", "talent pool", "talent network",
    "hr intern", "audio/video intern", "newsroom engineering",
    # Healthcare
    "nurse", "physician", "medical", "clinical", "therapist",
    # USAJobs-specific noise
    "border protection", "customs", "cbp officer",
    "agriculture specialist", "victim advocate", "family advocacy",
    "clinical counselor", "psychologist", "social worker",
    "field service technician", "property specialist",
    "inspector general",
    "contracting officer", "procurement",
    "laboratory",
    "law enforcement", "correctional", "detention",
    "logistics", "supply chain", "warehouse",
]

# Whole-word regex patterns — only block when term stands alone,
# not when it's part of a legitimate public affairs title
# e.g. "intelligence analyst" is noise, "intelligence community liaison" is legit
TITLE_BLOCKLIST_WHOLE_WORD = [
    r"\bscientist\b",
    r"\bresearcher\b",
    r"\bresearch\s+analyst\b",
    r"\bresearch\s+coordinator\b",
    r"\bnavy\s+(?!legislative|affairs|policy)\w+",
    r"\barmy\s+(?!policy|affairs|corps)\w+",
    r"\bmarine\s+(?!policy|affairs)\w+",
    r"\bintelligence\s+analyst\b",
    r"\bintelligence\s+officer\b",
    r"\bimmigration\s+(?!policy|reform|advocacy)\w+",
    r"\bacquisition\s+(?!communications|outreach)\w+",
    r"\binvestigator\b",
    r"\bsenior\s+counsel\b",
    r"\blaw\s+enforcement\b",
    r"\bmilitary\s+(?!affairs|policy|relations)\w+",
    r"\bsecurity\s+clearance\b",
    r"\bit\s+director\b",
    r"\bit\s+manager\b",
    r"\bdba\b",
    r"\bdatabase\s+admin",
    r"\bchief\s+financial\b",
    r"\bdirector\s+of\s+finance\b",
    r"\bvp\s+of\s+finance\b",
    r"\bfinance\s+director\b",
    r"\bevent\s+coordinator\b",
    r"\bevent\s+manager\b",
]


# "Openings" that are not real jobs.
PLACEHOLDER_TITLE = re.compile(r"don[\u2019']?t see (your|a|the)|interested in working at|resume pool|general (interest )?application|future openings")


def is_blocked(title: str) -> bool:
    t = title.lower()
    if PLACEHOLDER_TITLE.search(t):
        return True
    if any(term in t for term in TITLE_BLOCKLIST_SUBSTRING):
        return True
    if any(re.search(pattern, t) for pattern in TITLE_BLOCKLIST_WHOLE_WORD):
        return True
    # Block "Research Associate" unless it's a policy-qualified role
    if re.search(r"\bresearch\s+associate\b", t):
        policy_qualifiers = ["policy", "advocacy", "legislative", "political", "government"]
        if not any(w in t for w in policy_qualifiers):
            return True
    return False


# ─────────────────────────────────────────────
# Category rules
# ─────────────────────────────────────────────

CATEGORY_RULES = {
    "Political Campaigns": [
        "campaign", "field organizer", "canvass",
        "voter", "political director", "gotv", "election",
        "opposition research", "rapid response", "get out the vote",
    ],
    "Public Affairs & Lobbying": [
        "public affairs", "government relations", "lobby", "lobbying", "advocacy",
        "external affairs", "intergovernmental", "stakeholder",
        "state affairs", "federal affairs", "regulatory affairs",
    ],
    "Government & Policy": [
        "policy", "legislative", "congress", "senate", "house", "federal",
        "appropriations", "regulatory", "government affairs",
        "chief of staff", "deputy chief",
    ],
    "Communications & PR": [
        "communications", "media relations", "press secretary", "spokesperson",
        "public relations", "earned media", "digital strategy", "social media manager",
        "speechwriter", "speech writer", "digital director", "digital manager",
        "content strategist", "content manager", "messaging",
        "rapid response", "media strategist",
    ],
    "Nonprofit Advocacy": [
        "nonprofit", "grassroots", "organizing", "civic",
        "coalition", "outreach coordinator", "community organizer",
    ],
    "Political Media": [
        "reporter", "editor", "correspondent", "journalist", "newsroom",
        "newsletter", "columnist", "bureau chief", "anchor", "producer",
        "photojournalist", "videographer", "podcast",
    ],
}


def guess_category(title: str, desc: str = "") -> str:
    text = f"{title} {desc}".lower()
    # Match at the start of a word, so "house" does not match "warehouse".
    scores = {cat: sum(bool(re.search(r"\b" + re.escape(k), text)) for k in kws) for cat, kws in CATEGORY_RULES.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else "Government & Policy"


# ─────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────

def clean(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def truncate(text: str, max_chars: int = 1500) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars].rsplit(" ", 1)[0]


# ─────────────────────────────────────────────
# Description shown on the job page
#
# The board renders HTML, so keep simple formatting (paragraphs, lists,
# headings, bold, links), drop everything else, and only cut very long
# postings, at the end of a block, with all tags closed.
# ─────────────────────────────────────────────

DESCRIPTION_MAX_CHARS = 8000  # visible text, not counting tags
KEEP_TAGS = {"p", "ul", "ol", "li", "strong", "b", "em", "i", "h2", "h3", "h4", "br", "a"}
BLOCK_TAGS = {"p", "ul", "ol", "li", "h2", "h3", "h4"}
TAG_ALIASES = {"h1": "h2", "h5": "h4", "h6": "h4", "div": "p"}
CUT_NOTE = "<p><em>Description shortened. Use Apply to read the full posting.</em></p>"


class _Formatter(HTMLParser):
    def __init__(self, limit):
        super().__init__(convert_charrefs=True)
        self.limit, self.used, self.cut, self.skip = limit, 0, False, 0
        self.out, self.open = [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
            return
        tag = TAG_ALIASES.get(tag, tag)
        if self.cut or self.skip or tag not in KEEP_TAGS:
            return
        if tag == "br":
            self.out.append("<br>")
            return
        if tag in BLOCK_TAGS and self.used >= self.limit:
            self.cut = True
            return
        if tag in BLOCK_TAGS and "p" in self.open:
            self.handle_endtag("p")  # a paragraph cannot hold another block
        attr = ""
        if tag == "a":
            href = (dict(attrs).get("href") or "").strip()
            if not re.match(r"(https?:|mailto:)", href, re.I):
                return
            attr = f' href="{html.escape(href)}"'
        self.out.append(f"<{tag}{attr}>")
        self.open.append(tag)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(self.skip - 1, 0)
            return
        tag = TAG_ALIASES.get(tag, tag)
        if tag not in self.open:
            return
        while self.open:
            closed = self.open.pop()
            self.out.append(f"</{closed}>")
            if closed == tag:
                break

    def handle_data(self, data):
        if self.cut or self.skip:
            return
        data = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", data)
        data = re.sub(r"\s+", " ", data)
        # A single enormous block is cut at a word, never mid-tag.
        room = self.limit + 1000 - self.used
        if len(data) > room:
            data = data[:max(room, 0)].rsplit(" ", 1)[0]
            self.cut = True
        self.used += len(data)
        self.out.append(html.escape(data, quote=False))


def format_description(raw: str, limit: int = DESCRIPTION_MAX_CHARS) -> str:
    raw = raw or ""
    # Greenhouse sends its HTML escaped; turn it back into tags first.
    if "&lt;" in raw and not re.search(r"<[a-zA-Z/]", raw):
        raw = html.unescape(raw)
    if not re.search(r"</?[a-zA-Z][^>]*>", raw):  # plain text: keep line breaks as paragraphs
        raw = "".join(f"<p>{html.escape(line.strip())}</p>"
                      for line in html.unescape(raw).splitlines() if line.strip())
    parser = _Formatter(limit)
    parser.feed(raw)
    parser.close()
    out = "".join(parser.out) + "".join(f"</{t}>" for t in reversed(parser.open))
    emptied = 1
    while emptied:  # removing an empty tag can leave its parent empty
        out, emptied = re.subn(r"<(p|li|ul|ol|strong|b|em|i|h2|h3|h4)>\s*(?:<br>\s*)*</\1>", "", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out + CUT_NOTE if parser.cut else out


def lever_body(j: dict) -> str:
    """Lever splits a posting into intro, lists and closing text; join them."""
    parts = [j.get("description", "") or j.get("descriptionPlain", "") or ""]
    for x in j.get("lists", []):
        parts.append(f"<h3>{html.escape(x.get('text', '') or '')}</h3><ul>{x.get('content', '') or ''}</ul>")
    parts.append(j.get("salaryDescription", "") or "")
    parts.append(j.get("additional", "") or "")
    return "".join(parts)


def slugify(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[^a-z0-9\s-]", "", text)
    text = re.sub(r"[\s-]+", "-", text)
    return text.strip("-")


def classify_location_type(location: str, desc: str = "") -> str:
    """
    Three-way location classification: remote / hybrid / onsite.
    Job Boardly's importer supports all three as distinct values (see its
    Location type fallback dropdown), but the previous binary remote/onsite
    check folded "hybrid" postings into "remote" — mislabeling roles that
    explicitly require in-office days. Checked in this order because a
    posting can mention both "remote" (e.g. in a benefits blurb) and
    "hybrid" (in the actual work arrangement); hybrid should win when both
    appear.
    """
    text = f"{location} {desc}".lower()
    if "hybrid" in text:
        return "hybrid"
    if any(k in text for k in ["remote", "work from home", "distributed", "telework"]):
        return "remote"
    return "onsite"


LOCATION_TYPE_LABELS = {
    "remote": "Remote",
    "hybrid": "Hybrid",
    "onsite": "Onsite",
}


def guess_employment_type(title: str) -> str:
    t = title.lower()
    # Whole words only: "Internal" and "International" are not internships.
    if re.search(r"\b(interns?|internships?|fellows?|fellowships?)\b", t):
        return "INTERN"
    if re.search(r"\b(temporary|temp|term-limited|contract|contractor)\b", t):
        return "CONTRACTOR"
    if "part-time" in t or "part time" in t:
        return "PART_TIME"
    return "FULL_TIME"


# Job Boardly's "Job type" field expects exact wording from its own fixed
# list (Full-time, Part-time, Contract, Temporary, Volunteer, Internship,
# Apprentice, Casual). Maps our internal codes to the ones we actually use.
JOB_BOARDLY_TYPE_LABELS = {
    "FULL_TIME":  "Full-time",
    "PART_TIME":  "Part-time",
    "CONTRACTOR": "Contract",
    "INTERN":     "Internship",
}


def fetch_url(url: str, timeout: int = 15, retries: int = 3,
              method: str = "GET", data: bytes = None,
              extra_headers: dict = None) -> str:
    """
    Shared retry-with-backoff fetch helper. All fetchers should route
    through this rather than calling urlopen() directly, so a single
    transient network blip doesn't silently zero out a whole source
    for the day.
    """
    headers = {**BROWSER_HEADERS, **(extra_headers or {})}
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            if attempt == retries - 1:
                raise
            wait = 2 ** attempt
            log.warning("Fetch attempt %d failed (HTTP %s) for %s, retrying in %ds...",
                        attempt + 1, e.code, url, wait)
            time.sleep(wait)
        except Exception as e:
            if attempt == retries - 1:
                raise
            wait = 2 ** attempt
            log.warning("Fetch attempt %d failed (%s) for %s, retrying in %ds...",
                        attempt + 1, e, url, wait)
            time.sleep(wait)


# ─────────────────────────────────────────────
# Location limits
# Job Boardly's "Location limits" field restricts remote roles to a
# region/country. If left unmapped, it defaults remote jobs to "Worldwide."
#
# Every current source was originally US-based, so this used to be a flat
# hardcoded "United States" for every job. That broke once international
# postings started showing up (e.g. FleishmanHillard's Greenhouse board
# posting a Brussels internship) — those were getting mislabeled as US.
#
# guess_location_limit() checks the job's actual location string against a
# set of common non-US city/country signals and maps to the right country.
# Anything unmatched still falls back to "United States", since the large
# majority of our sources are genuinely US-based — extend this map as new
# international postings turn up.
#
# NOTE: matching is done with word-boundary regex, not plain substring —
# plain "in" checks let short keywords like "uk" match inside unrelated
# words (e.g. "Milwaukee", "Duke"), and "mexico" match inside "New Mexico".
# The US_STATE_EXCEPTIONS list handles the remaining collisions where a
# country name is also a legitimate US place name.
# ─────────────────────────────────────────────

DEFAULT_LOCATION_LIMIT = "United States"

# US place names that would otherwise collide with a country keyword below
# (e.g. "New Mexico" contains the word "mexico"). Checked before the
# country map so these always resolve to United States.
US_STATE_EXCEPTIONS = [
    "new mexico",
]

NON_US_LOCATION_MAP = {
    "brussels": "Belgium",
    "belgium": "Belgium",
    "london": "United Kingdom",
    "united kingdom": "United Kingdom",
    "uk": "United Kingdom",
    "toronto": "Canada",
    "vancouver": "Canada",
    "canada": "Canada",
    "paris": "France",
    "france": "France",
    "berlin": "Germany",
    "germany": "Germany",
    "dublin": "Ireland",
    "ireland": "Ireland",
    "singapore": "Singapore",
    "sydney": "Australia",
    "melbourne": "Australia",
    "australia": "Australia",
    "mexico city": "Mexico",
    "mexico": "Mexico",
    "geneva": "Switzerland",
    "switzerland": "Switzerland",
    "amsterdam": "Netherlands",
    "netherlands": "Netherlands",
    "madrid": "Spain",
    "spain": "Spain",
    "rome": "Italy",
    "milan": "Italy",
    "italy": "Italy",
    "tokyo": "Japan",
    "japan": "Japan",
    "hong kong": "Hong Kong",
    "nairobi": "Kenya",
    "kenya": "Kenya",
    "johannesburg": "South Africa",
    "south africa": "South Africa",
}


def guess_location_limit(location: str) -> str:
    loc = (location or "").lower()

    # Check US place-name exceptions first so they never fall through to
    # the country map (e.g. "New Mexico" contains "mexico").
    for exc in US_STATE_EXCEPTIONS:
        if re.search(rf"\b{re.escape(exc)}\b", loc):
            return DEFAULT_LOCATION_LIMIT

    for keyword, country in NON_US_LOCATION_MAP.items():
        if re.search(rf"\b{re.escape(keyword)}\b", loc):
            return country

    return DEFAULT_LOCATION_LIMIT


jobs = []
seen = set()

seen_network_content = set()

# Reverse lookup: board slug -> network name, built once at import time.
GREENHOUSE_BOARD_TO_NETWORK = {
    board: network
    for network, boards in GREENHOUSE_NETWORK_GROUPS.items()
    for board in boards
}


def is_network_duplicate(board: str, title: str, location: str) -> bool:
    """
    Returns True (and records the key) if this title+location was already
    seen from another board in the same holding-company network. Boards
    are processed in GREENHOUSE_BOARDS order, so whichever board is listed
    first "wins" — GREENHOUSE_BOARDS lists berlinrosen before orchestra,
    so the more specific brand name is kept over the parent company's
    duplicate listing.
    """
    network = GREENHOUSE_BOARD_TO_NETWORK.get(board)
    if not network:
        return False
    key = (network, title.strip().lower(), location.strip().lower())
    if key in seen_network_content:
        return True
    seen_network_content.add(key)
    return False


# ─────────────────────────────────────────────
# Feed validity window
#
# valid_through is INTENTIONALLY decoupled from each job's real posted
# date. We now pull true posting dates from every source (Greenhouse
# updated_at, Lever createdAt, Workday postedOn, etc.) for accurate
# date_posted display/sorting — but deriving valid_through from that same
# real date is wrong: many boards carry postings that are genuinely still
# open well past 90 days (e.g. Politico's large Workday board, or any
# Greenhouse board where updated_at reflects a stale "last touched"
# timestamp rather than a fresh one). If valid_through were posted_date +
# 90 days, those jobs would arrive from the scrape already "expired" in
# Job Boardly's eyes, even though they're still live on the source's own
# careers page — which is almost certainly what caused this run's
# Active/Expired split (112 active vs 371 expired out of 483 total) to
# look so far off from a normal day's numbers.
#
# valid_through should answer "how long has THIS FEED considered the job
# live," not "how old is the original posting." So it's anchored to the
# scrape date (today) instead: every job confirmed present in today's run
# gets a fresh validity window, regardless of how old the underlying
# posting actually is. A job that's genuinely gone simply stops appearing
# in a future scrape/re-import; valid_through doesn't need to do that job
# for us.
# ─────────────────────────────────────────────
FEED_VALIDITY_DAYS = 90


# ─────────────────────────────────────────────
# Pay
#
# Read from the FULL posting, before truncate(): pay is usually near the
# bottom and was being cut off. Structured ATS fields win over text.
# USD only. Anything uncertain is left blank rather than guessed.
# ─────────────────────────────────────────────

_AMT = r"\$\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s?([kK]\b)?"
PAY_RANGE_RE = re.compile(
    _AMT + r"(?:\s?(?:USD))?(?:\s?(?:/|per )\s?(?:year|yr|hour|hr))?\s?(?:-|–|—|to|and)\s?"
    r"\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?\s?([kK]\b)?"
)
PAY_SINGLE_RE = re.compile(_AMT)
PAY_CONTEXT_RE = re.compile(r"salary|compensation|\bpay\b|\bwage|hourly rate|pay rate|stipend", re.I)
PAY_HOURLY_RE = re.compile(r"^\W{0,3}(?:USD\s)?(?:(?:/|per |an )\s?(?:hour|hr\b)|hourly)", re.I)
PAY_ANNUAL_RE = re.compile(r"^\W{0,3}(?:USD\s)?(?:(?:/|per |a )\s?(?:year|yr\b)|annually|annual)", re.I)


def _amount(whole, cents, k):
    value = float(whole.replace(",", "") + ("." + cents if cents else ""))
    return value * 1000 if k else value


# Figures that are not base pay in US dollars.
PAY_SCALE_RE = re.compile(r"^\s?(?:million|billion|mm\b|m\b|bn\b|b\b)", re.I)
PAY_NOT_BASE_BEFORE_RE = re.compile(r"(?:bonus|401\(?k\)?|match|reimburs|tuition|allowance|relocation)[^.;$]{0,30}$", re.I)
PAY_NOT_BASE_AFTER_RE = re.compile(r"^(?:\s?(?:(?:signing|sign-on|referral|retention|wellness|phone|cell|home|office|internet|transit|learning|development|education|annual|monthly)[\s-]){0,2}(?:bonus|reimburs|stipend|allowance|relocation)|\W{0,3}CAD\b)|^\W{0,3}(?:(?:per|a|each) (?:month|week|day)|monthly|weekly)", re.I)
PAY_HOURLY_BEFORE_RE = re.compile(r"hourly|per hour|pay rate", re.I)


def _not_base_pay(before: str, after: str) -> bool:
    return bool(PAY_SCALE_RE.search(after) or PAY_NOT_BASE_BEFORE_RE.search(before)
                or PAY_NOT_BASE_AFTER_RE.search(after))


def _valid_pay(low, high, period):
    floor, ceiling = (7, 300) if period == "hour" else (20000, 1000000)
    return floor <= low <= high <= ceiling and high <= low * 4


def extract_pay(text: str):
    """Returns (min, max, "year"|"hour") or None."""
    text = html.unescape(html.unescape(text or ""))
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", html.unescape(text))

    if re.search(r"\bCAD\b|\bC\$", text):
        return None  # Canadian dollars

    found = []
    for m in PAY_RANGE_RE.finditer(text):
        before = text[max(0, m.start() - 150):m.start()]
        after = text[m.end():m.end() + 40]
        if _not_base_pay(before, after):
            continue
        stated = PAY_HOURLY_RE.search(after) or PAY_ANNUAL_RE.search(after)
        context = PAY_CONTEXT_RE.search(before)
        if not context and re.search(r"grant|budget|gift|donor|revenue|raise", before[-80:], re.I):
            continue
        if not (stated or context):
            continue  # e.g. donor gift sizes or program budgets
        k_low, k_high = m.group(3), m.group(6)
        low = _amount(m.group(1), m.group(2), k_low)
        high = _amount(m.group(4), m.group(5), k_high)
        if k_high and not k_low and low < 1000:
            low *= 1000  # "$85-95k"
        hourly = PAY_HOURLY_RE.search(after) or (high <= 300 and PAY_HOURLY_BEFORE_RE.search(before[-60:]))
        period = "hour" if hourly else "year"
        if _valid_pay(low, high, period):
            found.append((low, high, period))

    if not found:
        for m in PAY_SINGLE_RE.finditer(text):
            before = text[max(0, m.start() - 60):m.start()]
            after = text[m.end():m.end() + 40]
            if _not_base_pay(before, after):
                continue
            if not (PAY_CONTEXT_RE.search(before) or PAY_HOURLY_RE.search(after)):
                continue
            value = _amount(m.group(1), m.group(2), m.group(3))
            hourly = PAY_HOURLY_RE.search(after) or (value <= 300 and PAY_HOURLY_BEFORE_RE.search(before))
            period = "hour" if hourly else "year"
            if _valid_pay(value, value, period):
                found.append((value, value, period))
                break

    if not found:
        return None
    # Several location bands: show the full span for the first period listed.
    period = found[0][2]
    same = [f for f in found if f[2] == period]
    return min(f[0] for f in same), max(f[1] for f in same), period


def lever_pay(job: dict):
    r = job.get("salaryRange") or {}
    try:
        if r.get("currency", "USD") != "USD":
            return None
        period = "hour" if "hour" in str(r.get("interval", "")).lower() else "year"
        low, high = float(r["min"]), float(r["max"])
    except (KeyError, TypeError, ValueError):
        return None
    return (low, high, period) if _valid_pay(low, high, period) else None


def ashby_pay(job: dict):
    comp = job.get("compensation") or {}
    for c in comp.get("summaryComponents") or []:
        if c.get("compensationType") != "Salary" or c.get("currencyCode") != "USD":
            continue
        period = "hour" if "HOUR" in str(c.get("interval", "")).upper() else "year"
        try:
            low, high = float(c["minValue"]), float(c["maxValue"])
        except (KeyError, TypeError, ValueError):
            continue
        if _valid_pay(low, high, period):
            return low, high, period
    return None


def pay_fields(pay) -> dict:
    if not pay:
        return {"salary": "", "salary_min": "", "salary_max": "",
                "salary_currency": "", "salary_schedule": ""}
    low, high, period = pay

    def fmt(v):
        return f"${v:,.2f}" if v % 1 else f"${v:,.0f}"

    shown = fmt(low) if low == high else f"{fmt(low)} - {fmt(high)}"
    return {
        "salary":          f"{shown} per {period}",
        "salary_min":      f"{low:g}" if low < 1000 else f"{low:.0f}",
        "salary_max":      f"{high:g}" if high < 1000 else f"{high:.0f}",
        "salary_currency": "USD",
        "salary_schedule": "hourly" if period == "hour" else "yearly",
    }


# ─────────────────────────────────────────────
# Core ingestion
# ─────────────────────────────────────────────

def add_job(source, raw_id, title, company, apply_url,
            description="", location="", posted=None,
            pay=None, pay_text="", body=None):

    # Some boards put the job title in the location field.
    if location and location.strip().lower() == title.strip().lower():
        location = ""

    if is_blocked(title):
        log.info("Skipping (blocklist): %s @ %s", title, company)
        return

    job_id = f"{source}-{company}-{raw_id}"

    if job_id in seen:
        return
    seen.add(job_id)

    # Must run before truncate() -- see the Pay section.
    pay = pay or extract_pay(f"{description} {pay_text}")
    shown = format_description(body or description)
    description = truncate(clean(description))  # used only for sorting into categories
    category = guess_category(title, description)
    location_type = classify_location_type(location, description)
    employment_type = guess_employment_type(title)
    location_limit = guess_location_limit(location)
    logo_url = get_company_logo(company.strip())

    # Include raw_id in slug to prevent collisions when same company
    # posts multiple roles with identical titles
    slug = slugify(f"{title.strip()}-{company.strip()}-{raw_id}")
    canonical_url = f"{BASE_URL}/jobs/{slug}/"

    if posted:
        posted = str(posted)
        if re.match(r"^\d{13}$", posted):
            posted = datetime.fromtimestamp(int(posted) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
        else:
            posted = posted[:10]
    else:
        posted = str(date.today())

    try:
        posted_date = datetime.strptime(posted, "%Y-%m-%d").date()
    except ValueError:
        posted_date = date.today()

    # date_posted uses the real (or best-guess) posting date, for accurate
    # display/sorting. valid_through is anchored to today's scrape date —
    # NOT posted_date — so a genuinely old-but-still-live posting doesn't
    # import as already expired. See FEED_VALIDITY_DAYS note above.
    posted = str(posted_date)
    valid_through = str(date.today() + timedelta(days=FEED_VALIDITY_DAYS))

    jobs.append({
        "job_id":          job_id,
        "title":           html.unescape(title.strip()),
        "company":         company.strip(),
        "slug":            slug,
        "canonical_url":   canonical_url,
        "description":     shown,
        "apply_url":       apply_url,
        "category":        category,
        "location_type":   location_type,
        "office_location": location,
        "location_limit":  location_limit,
        # Compatibility alias — Job Boardly's "Location type" field needs an
        # exact-match value ("Remote" / "Onsite" / "Hybrid"). office_location
        # is messy free text and won't match cleanly, so we reuse the old,
        # unused "location" field name (already recognized by Job Boardly)
        # to carry a clean categorical value instead.
        "location":        LOCATION_TYPE_LABELS[location_type],
        # Compatibility alias — Job Boardly's importer has a stale, cached
        # field list left over from an older feed schema (it still knows
        # "post_state" but has never rescanned to discover "location_limit").
        # Duplicating the value here lets it be mapped without recreating
        # the importer. Safe to remove once Job Boardly rescans the feed.
        "post_state":      location_limit,
        "employment_type": employment_type,
        # Compatibility alias — Job Boardly's stale field cache recognizes
        # "type" but not "employment_type". Same pattern as location/post_state.
        "type":            JOB_BOARDLY_TYPE_LABELS.get(employment_type, "Full-time"),
        "date_posted":     posted,
        "valid_through":   valid_through,
        "source":          source,
        # Company logo — resolved via get_company_logo() (Clearbit lookup
        # or manual override). Three field-name aliases are included since
        # it's not yet confirmed which one Job Boardly's importer maps to;
        # once confirmed in the field-mapping screen, delete the other two.
        **pay_fields(pay),
        "logo":            logo_url,
        "image":           logo_url,
        "company_logo":    logo_url,
    })

    log.info("+ %s @ %s", title, company)


# ─────────────────────────────────────────────
# Greenhouse — official boards-api JSON endpoint
# GET https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true
# More reliable than HTML scraping — returns clean paginated JSON
#
# NOTE — posted date: the public boards-api response does NOT include the
# job's original posting date (no "opened_at"/"first_published" field
# exists on this endpoint). The closest available proxy is "updated_at",
# passed through as `posted` below — used only for date_posted display now.
# It no longer affects valid_through (see FEED_VALIDITY_DAYS note in
# add_job() above), so a stale updated_at can't cause a still-live job to
# import as expired anymore.
# ─────────────────────────────────────────────

def fetch_greenhouse():
    log.info("=== Greenhouse ===")

    for board in GREENHOUSE_BOARDS:
        try:
            url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
            log.info("Fetching %s", url)

            raw = fetch_url(url, extra_headers={"Accept": "application/json"})
            data = json.loads(raw)

            display_name = GREENHOUSE_NAMES.get(board, board.title())
            job_list = data.get("jobs", [])
            found = 0

            for j in job_list:
                job_id = str(j.get("id", ""))
                title = j.get("title", "")
                location = (
                    j.get("location", {}).get("name", "")
                    if isinstance(j.get("location"), dict)
                    else ""
                )
                apply_url = j.get("absolute_url", f"https://job-boards.greenhouse.io/{board}/jobs/{job_id}")
                desc = j.get("content", "") or ""
                # Best available proxy for posted date — see module note above.
                posted = j.get("updated_at", "")

                if board in GREENHOUSE_US_ONLY_BOARDS and not is_us_posting(location, title):
                    log.info("Skipping (non-US office): %s @ %s [%s]", title, display_name, location)
                    continue

                if is_network_duplicate(board, title, location):
                    log.info("Skipping (network duplicate): %s @ %s [%s]", title, display_name, location)
                    continue

                if title and job_id:
                    add_job("greenhouse", job_id, title, display_name, apply_url, desc, location, posted)
                    found += 1

            log.info("Greenhouse %s: %d jobs", board, found)
            time.sleep(0.3)

        except urllib.error.HTTPError as e:
            if e.code == 404:
                log.warning("Greenhouse %s: board not found (404) — remove from list", board)
            else:
                log.warning("Greenhouse error %s: HTTP %s", board, e.code)
        except Exception as e:
            log.warning("Greenhouse error %s: %s", board, e)


# ─────────────────────────────────────────────
# Lever — official Postings API
# GET https://api.lever.co/v0/postings/{slug}?mode=json
# ─────────────────────────────────────────────

def fetch_lever():
    log.info("=== Lever ===")

    for company in LEVER_COMPANIES:
        try:
            url = f"https://api.lever.co/v0/postings/{company}?mode=json"
            log.info("Fetching %s", url)

            raw = fetch_url(url, extra_headers={"Accept": "application/json"})
            postings = json.loads(raw)

            display_name = LEVER_NAMES.get(company, company.title())
            found = 0

            for j in postings:
                job_id = j.get("id", "")
                title = j.get("text", "")
                apply_url = j.get("hostedUrl", j.get("applyUrl", ""))
                desc = j.get("descriptionPlain", "") or j.get("description", "")

                categories = j.get("categories", {})
                location = categories.get("location", "")
                if not location:
                    lists = j.get("lists", [])
                    location = lists[0].get("text", "") if lists else ""

                posted = str(j.get("createdAt", ""))

                if company in LEVER_REQUIRE_POLICY_KEYWORD_COMPANIES and not has_policy_signal(title, desc):
                    log.info("Skipping (no policy/advocacy signal): %s @ %s", title, display_name)
                    continue

                required = LEVER_REQUIRE_TITLE_KEYWORDS.get(company)
                if required and not any(term in title.lower() for term in required):
                    log.info("Skipping (title not on topic): %s @ %s", title, display_name)
                    continue

                if title and job_id:
                    extra = " ".join(
                        [j.get("salaryDescription", "") or "", j.get("additional", "") or ""]
                        + [x.get("content", "") or "" for x in j.get("lists", [])]
                    )
                    add_job("lever", job_id, title, display_name, apply_url, desc, location, posted,
                            pay=lever_pay(j), pay_text=extra, body=lever_body(j))
                    found += 1

            log.info("Lever %s: %d jobs", company, found)
            time.sleep(0.3)

        except urllib.error.HTTPError as e:
            if e.code == 404:
                log.warning("Lever %s: board not found (404) — remove from list", company)
            else:
                log.warning("Lever error %s: HTTP %s", company, e.code)
        except Exception as e:
            log.warning("Lever error %s: %s", company, e)


# ─────────────────────────────────────────────
# Ashby — public Job Board Posting API
# GET https://api.ashbyhq.com/posting-api/job-board/{boardName}
# No auth required for public boards. Returns { "jobs": [...] }.
# ─────────────────────────────────────────────

def fetch_ashby():
    if not ASHBY_BOARDS:
        return

    log.info("=== Ashby ===")

    for board in ASHBY_BOARDS:
        try:
            url = f"https://api.ashbyhq.com/posting-api/job-board/{board}?includeCompensation=true"
            log.info("Fetching %s", url)

            raw = fetch_url(url, extra_headers={"Accept": "application/json"})
            data = json.loads(raw)

            display_name = ASHBY_NAMES.get(board, board.replace("-", " ").title())
            job_list = data.get("jobs", [])
            found = 0

            for j in job_list:
                job_id = str(j.get("id", ""))
                title = j.get("title", "")

                # Ashby's field naming has varied across board versions —
                # check both observed variants defensively.
                location = j.get("location") or j.get("locationName") or ""

                desc = j.get("descriptionHtml", "") or j.get("descriptionPlain", "")
                apply_url = (
                    j.get("applyUrl")
                    or j.get("jobUrl")
                    or f"https://jobs.ashbyhq.com/{board}/{job_id}"
                )
                posted = j.get("publishedAt", "")

                if board in ASHBY_REQUIRE_POLICY_KEYWORD_BOARDS and not has_policy_signal(title, desc):
                    log.info("Skipping (no policy/advocacy signal): %s @ %s", title, display_name)
                    continue

                if title and job_id:
                    add_job("ashby", job_id, title, display_name, apply_url, desc, location, posted, pay=ashby_pay(j))
                    found += 1

            log.info("Ashby %s: %d jobs", board, found)
            time.sleep(0.3)

        except urllib.error.HTTPError as e:
            if e.code == 404:
                log.warning("Ashby %s: board not found (404) — remove from list", board)
            else:
                log.warning("Ashby error %s: HTTP %s", board, e.code)
        except Exception as e:
            log.warning("Ashby error %s: %s", board, e)


# ─────────────────────────────────────────────
# Rippling — public Job Board API
# GET https://ats.rippling.com/api/v2/board/{board_slug}/jobs?page=0&pageSize=50
# No auth required. Listing endpoint returns titles/departments/locations
# but not descriptions — same tradeoff as Greenhouse, where a full posted
# date isn't guaranteed to be present either.
#
# NOTE — posted date: the listing endpoint's exact field name for a
# publish date hasn't been confirmed against a live response, so this
# tries a fallback chain of the field names Rippling (and similar ATSes)
# commonly use. If none of these match the real response shape, this
# falls back to "today" — worth logging a sample response once and
# hardcoding the correct field name here. This only affects the
# date_posted display value now — it can no longer cause a live job to
# import as expired, since valid_through is anchored to the scrape date
# (see FEED_VALIDITY_DAYS note in add_job() above).
#
# IMPORTANT: the listing endpoint also omits job descriptions entirely
# (unlike Greenhouse/Lever/Ashby, which include them inline). Rippling
# requires a secondary per-job detail call to get the description body —
# handled below via fetch_rippling_job_detail().
#
# NOTE: this is Rippling's own native ATS API (ats.rippling.com), which is
# a different product from "rippling-ats.com" — a legacy domain Rippling
# kept after acquiring HiringThing. Sites on rippling-ats.com (e.g. Rising
# Tide Interactive) run on HiringThing's platform, not this one, and won't
# resolve against this endpoint. If a board slug 404s here despite the
# company's careers page looking like Rippling, check which product it's
# actually on before assuming the slug is wrong.
# ─────────────────────────────────────────────

def fetch_rippling_job_detail(board: str, job_id: str) -> str:
    """
    Rippling's list endpoint doesn't return job descriptions, so each job
    needs its own detail fetch. Returns the description HTML/text, or ""
    if the detail call fails (a missing description shouldn't drop the
    job — it should still show up, just without body copy).
    """
    try:
        url = f"https://ats.rippling.com/api/v2/board/{board}/jobs/{job_id}"
        raw = fetch_url(url, extra_headers={"Accept": "application/json"})
        data = json.loads(raw)
        return data.get("description", "") or data.get("descriptionHtml", "") or ""
    except Exception as e:
        log.warning("Rippling detail fetch failed for job %s: %s", job_id, e)
        return ""


def fetch_rippling():
    if not RIPPLING_BOARDS:
        return

    log.info("=== Rippling ===")

    for board in RIPPLING_BOARDS:
        try:
            display_name = RIPPLING_NAMES.get(board, board.replace("-", " ").title())
            found = 0
            page = 0

            while True:
                url = f"https://ats.rippling.com/api/v2/board/{board}/jobs?page={page}&pageSize=50"
                log.info("Fetching %s", url)

                raw = fetch_url(url, extra_headers={"Accept": "application/json"})
                data = json.loads(raw)

                for j in data.get("items", []):
                    job_id = j.get("id", "")
                    title = j.get("name", "")
                    apply_url = j.get("url", "")

                    locations = j.get("locations", [])
                    location = locations[0].get("name", "") if locations else ""

                    # Fallback chain — exact field name unconfirmed against a
                    # live response. See module note above.
                    posted = (
                        j.get("publishedAt")
                        or j.get("postedAt")
                        or j.get("createdAt")
                        or j.get("datePosted")
                        or ""
                    )

                    desc = fetch_rippling_job_detail(board, job_id) if job_id else ""

                    if title and job_id:
                        add_job("rippling", job_id, title, display_name, apply_url, desc, location, posted)
                        found += 1
                        time.sleep(0.2)

                total_pages = data.get("totalPages", 1)
                page += 1
                if page >= total_pages:
                    break
                time.sleep(0.3)

            log.info("Rippling %s: %d jobs", board, found)
            time.sleep(0.3)

        except urllib.error.HTTPError as e:
            if e.code == 404:
                log.warning("Rippling %s: board not found (404) — remove from list", board)
            else:
                log.warning("Rippling error %s: HTTP %s", board, e.code)
        except Exception as e:
            log.warning("Rippling error %s: %s", board, e)


# ─────────────────────────────────────────────
# Workable — public API
#
# Two account generations exist and return jobs through different public
# endpoints:
#   - Classic accounts:  https://apply.workable.com/api/v3/accounts/{slug}/jobs
#     (results under "results")
#   - Newer accounts on Workable's "Jobs by Workable" candidate experience
#     (recognizable by careers pages like jobs.workable.com/company/{opaque
#     id}/...) don't return data through the v3 endpoint even though their
#     classic apply.workable.com/{slug}/ page still resolves for browsers.
#     These need the documented public widget endpoint instead:
#     https://www.workable.com/api/accounts/{slug}?details=true
#     (results under "jobs")
#
# fetch_workable_jobs_raw() tries v3 first (it's what's confirmed working
# for our original accounts) and only falls back to the widget endpoint if
# v3 comes back empty, so existing working sources take the fast path and
# only newer-platform accounts (e.g. Movement Labs) pay the extra request.
# ─────────────────────────────────────────────

def fetch_workable_jobs_raw(company: str):
    """
    Returns (list_of_raw_job_dicts, endpoint_used) for a Workable account.
    endpoint_used is "v3" or "widget", or None if both attempts failed —
    useful for logging which shape of job dict downstream code is holding.
    """
    try:
        url = f"https://apply.workable.com/api/v3/accounts/{company}/jobs"
        log.info("Fetching %s", url)
        raw = fetch_url(url, extra_headers={"Accept": "application/json"})
        data = json.loads(raw)
        results = data.get("results", [])
        if results:
            return results, "v3"
    except urllib.error.HTTPError as e:
        if e.code != 404:
            log.warning("Workable v3 error %s: HTTP %s", company, e.code)
    except Exception as e:
        log.warning("Workable v3 fetch failed for %s: %s", company, e)

    # Fall back to the widget endpoint — covers accounts on Workable's
    # newer platform where v3 returns an empty (but valid) results list.
    try:
        url = f"https://www.workable.com/api/accounts/{company}?details=true"
        log.info("Fetching %s (fallback)", url)
        raw = fetch_url(url, extra_headers={"Accept": "application/json"})
        data = json.loads(raw)
        return data.get("jobs", []), "widget"
    except urllib.error.HTTPError as e:
        if e.code == 404:
            log.warning("Workable %s: board not found (404) on both endpoints — remove from list", company)
        else:
            log.warning("Workable widget error %s: HTTP %s", company, e.code)
    except Exception as e:
        log.warning("Workable widget fetch failed for %s: %s", company, e)

    return [], None


def fetch_workable():
    if not WORKABLE_COMPANIES:
        return

    log.info("=== Workable ===")

    for company in WORKABLE_COMPANIES:
        try:
            job_list, endpoint = fetch_workable_jobs_raw(company)
            display_name = WORKABLE_NAMES.get(company, company.replace("-", " ").title())
            found = 0

            for j in job_list:
                # shortcode/id may come back as an int — always stringify
                # since job_id flows into slug/string formatting downstream.
                job_id = str(j.get("shortcode", j.get("id", "")))
                title = j.get("title", "")

                # Location shape differs between endpoints: v3 gives
                # {city, region}; widget sometimes gives a flat
                # "location_str" instead. Check both.
                location = j.get("location", {}) or {}
                loc_str = (
                    location.get("location_str")
                    or ", ".join(filter(None, [location.get("city", ""), location.get("region", "")]))
                )

                # Widget-endpoint jobs carry their own apply link (url /
                # application_url / shortlink); v3 jobs don't, so we
                # construct the standard apply.workable.com pattern instead.
                apply_url = (
                    j.get("application_url")
                    or j.get("url")
                    or j.get("shortlink")
                    or f"https://apply.workable.com/{company}/j/{job_id}/"
                )

                desc = j.get("full_description", "") or j.get("description", "")
                posted = (j.get("published_on") or str(date.today()))[:10]

                if title and job_id:
                    add_job("workable", job_id, title, display_name, apply_url, desc, loc_str, posted)
                    found += 1

            log.info("Workable %s: %d jobs (via %s)", company, found, endpoint or "no working endpoint")
            time.sleep(0.3)

        except Exception as e:
            log.warning("Workable error %s: %s", company, e)


# ─────────────────────────────────────────────
# Workday — stable internal REST API
#
# The real cxs API path repeats the tenant name twice — once as the
# subdomain, and again as its own path segment right after /wday/cxs/,
# followed by the site slug:
#   POST https://{tenant}.wd###.myworkdayjobs.com/wday/cxs/{tenant}/{slug}/jobs
#
# e.g. for Politico (politico.wd108.myworkdayjobs.com/POLITICO):
#   https://politico.wd108.myworkdayjobs.com/wday/cxs/politico/POLITICO/jobs
#
# Tenant is derived from the host's first subdomain segment (lowercased,
# since Workday tenant slugs in the API path are lowercase even when the
# public-facing site slug/host casing varies). Getting this wrong returns
# an HTTP 400 — Workday's server-side validation rejects the malformed
# path outright rather than 404ing, which can look like a slug/auth issue
# when it's actually just a missing path segment.
# ─────────────────────────────────────────────

def fetch_workday_job_detail(host: str, tenant: str, slug: str, external_path: str) -> tuple[str, str]:
    """
    Workday's list endpoint (used above) only returns title/location and a
    *relative* posted string ("Posted Today", "Posted 30+ Days Ago") — never
    an ISO date, despite looking like one occasionally. The individual job
    detail lives at the same cxs path with the job's externalPath appended,
    fetched via GET rather than the listing's POST:
        https://{host}/wday/cxs/{tenant}/{slug}{external_path}
    That detail response carries the real ISO posting date at
    jobPostingInfo.startDate (e.g. "2026-07-01T00:00:00.000Z") alongside the
    description — the correct source of truth for "how old is this posting",
    confirmed against Workday's own API shape. We already make this request
    per job for the description, so returning both here is free.
    Returns (description, iso_posted_date), each "" if the detail call fails
    or externalPath is missing — a missing description/date shouldn't drop
    the job, it should just show up without body copy / with a best-guess date.
    """
    if not external_path:
        return "", ""
    try:
        url = f"https://{host}/wday/cxs/{tenant}/{slug}{external_path}"
        raw = fetch_url(url, extra_headers={"Accept": "application/json"})
        data = json.loads(raw)
        info = data.get("jobPostingInfo", {})
        desc = info.get("jobDescription", "") or ""
        start_date = str(info.get("startDate", "") or "")[:10]
        if not re.match(r"\d{4}-\d{2}-\d{2}", start_date):
            start_date = ""
        return desc, start_date
    except Exception as e:
        log.warning("Workday detail fetch failed for %s: %s", external_path, e)
        return "", ""


def fetch_workday():
    log.info("=== Workday ===")

    for company in WORKDAY_COMPANIES:
        slug = company["slug"]
        host = company["host"]
        name = company["name"]
        tenant = host.split(".")[0].lower()

        try:
            url = f"https://{host}/wday/cxs/{tenant}/{slug}/jobs"
            log.info("Fetching %s", url)

            payload = json.dumps({
                "limit": 20,
                "offset": 0,
                "searchText": "",
                "appliedFacets": {},
            }).encode("utf-8")

            raw = fetch_url(
                url, method="POST", data=payload,
                extra_headers={"Accept": "application/json", "Content-Type": "application/json"},
            )
            data = json.loads(raw)

            job_postings = data.get("jobPostings", [])
            total = data.get("total", len(job_postings))
            found = 0

            def process_posting(j):
                nonlocal found
                external_path = j.get("externalPath", "")
                # externalPath looks like "/job/Washington-DC/Policy-Analyst_JR-12345"
                job_id = external_path.split("_")[-1] if "_" in external_path else (
                    external_path.strip("/").replace("/", "-") or hashlib.md5(str(j).encode()).hexdigest()[:8]
                )
                title = j.get("title", "")
                location = j.get("locationsText", "")
                apply_url = f"https://{host}/{slug}{external_path}" if external_path else f"https://{host}/{slug}/jobs"

                if not title or not job_id:
                    return

                # Check the blocklist BEFORE the per-job detail fetch, not
                # after. Large global Workday boards are often overwhelmingly
                # non-policy roles (engineering, health, finance, etc.) that
                # is_blocked() throws out anyway — fetching a full
                # description first just to discard it a moment later wastes
                # a network round-trip per filtered job. add_job() still runs
                # its own is_blocked() check too (titles from other sources
                # go through it directly), so this is a fast-path skip, not
                # a duplicate rule to maintain.
                if is_blocked(title):
                    log.info("Skipping (blocklist, pre-fetch): %s @ %s", title, name)
                    return

                desc, iso_posted = fetch_workday_job_detail(host, tenant, slug, external_path) if external_path else ("", "")
                # The listing's own postedOn field is a relative string
                # ("Posted Today", "Posted 30+ Days Ago"), never a usable
                # date — see fetch_workday_job_detail(). Use the detail
                # call's real ISO startDate instead; only fall back to
                # today() if that call failed too, so a network hiccup
                # doesn't drop the job.
                posted = iso_posted or str(date.today())
                add_job("workday", job_id, title, name, apply_url, desc, location, posted)
                found += 1
                time.sleep(0.2)

            for j in job_postings:
                process_posting(j)

            log.info("Workday %s: %d/%d jobs fetched (page 1)", name, found, total)

            # Paginate if there are more results
            offset = 20
            while offset < total:
                payload = json.dumps({
                    "limit": 20,
                    "offset": offset,
                    "searchText": "",
                    "appliedFacets": {},
                }).encode("utf-8")
                raw = fetch_url(
                    url, method="POST", data=payload,
                    extra_headers={"Accept": "application/json", "Content-Type": "application/json"},
                )
                data = json.loads(raw)
                for j in data.get("jobPostings", []):
                    process_posting(j)
                offset += 20
                time.sleep(0.3)

            log.info("Workday %s: %d total jobs ingested", name, found)
            time.sleep(0.5)

        except urllib.error.HTTPError as e:
            log.warning("Workday error %s: HTTP %s — check slug matches URL path exactly", name, e.code)
        except Exception as e:
            log.warning("Workday error %s: %s", name, e)


# ─────────────────────────────────────────────
# ClearCompany / HRMDirect — public RSS feed, no auth
#   GET https://{company}.hrmdirect.com/employment/rss.php?search=true&dept=-1
#
# IMPORTANT: the bare feed URL (no query string) can silently return zero
# <item> elements even for an employer with real open postings — confirmed
# against a live account (Aspen Institute) during research: the plain
# .../rss.php came back empty while the same employer's job-openings.php
# page showed 16 real listings, and appending ?search=true&dept=-1 to the
# feed URL then returned all 16 correctly. So the search/dept params below
# are load-bearing, not decorative — never drop them or call the bare path.
#
# Each <item> has title / link / description / pubDate but no dedicated
# location field, so location is passed through as "" and
# classify_location_type()/guess_location_limit() fall back on the
# description text, same as they would for any other source with missing
# structured location. The job ID is pulled from the "req" query
# parameter on <link> (…/employment/view.php?req=3777140) since the feed
# has no <guid>; a link that doesn't match that pattern falls back to a
# short hash of the link itself so a job is never silently dropped for
# lacking a recognizable ID.
# ─────────────────────────────────────────────

HRMDIRECT_REQ_ID_RE = re.compile(r"[?&]req=(\d+)")

def fetch_hrmdirect():
    if not HRMDIRECT_COMPANIES:
        return

    log.info("=== HRMDirect ===")

    for company in HRMDIRECT_COMPANIES:
        try:
            url = f"https://{company}.hrmdirect.com/employment/rss.php?search=true&dept=-1"
            log.info("Fetching %s", url)
            raw = fetch_url(url, extra_headers={"Accept": "application/rss+xml, application/xml, text/xml"})

            display_name = HRMDIRECT_NAMES.get(company, company.replace("-", " ").title())
            found = 0

            try:
                root = ET.fromstring(raw)
            except ET.ParseError as e:
                log.warning("HRMDirect %s: could not parse RSS XML: %s", company, e)
                continue

            for item in root.iter("item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = item.findtext("description") or ""
                pub_date_raw = (item.findtext("pubDate") or "").strip()

                id_match = HRMDIRECT_REQ_ID_RE.search(link)
                job_id = id_match.group(1) if id_match else hashlib.md5(link.encode()).hexdigest()[:10]

                # pubDate is RFC 822 (e.g. "Mon, 03 Aug 2026 04:00:00 +0100"),
                # not YYYY-MM-DD, so it needs real parsing rather than the
                # posted[:10] slice most other fetchers use — that slice
                # would just grab "Mon, 03 A" here and get discarded by
                # add_job()'s own date parsing anyway, silently defaulting
                # every job's posted date to today.
                posted = str(date.today())
                if pub_date_raw:
                    try:
                        posted = parsedate_to_datetime(pub_date_raw).strftime("%Y-%m-%d")
                    except (TypeError, ValueError) as e:
                        log.warning("HRMDirect %s: could not parse pubDate %r: %s", company, pub_date_raw, e)

                if title and job_id and link:
                    add_job("hrmdirect", job_id, title, display_name, link, desc, "", posted)
                    found += 1

            log.info("HRMDirect %s: %d jobs", company, found)
            time.sleep(0.3)

        except urllib.error.HTTPError as e:
            log.warning("HRMDirect error %s: HTTP %s", company, e.code)
        except Exception as e:
            log.warning("HRMDirect error %s: %s", company, e)


# ─────────────────────────────────────────────
# Hiring Pulse
#
# Turns the day's `jobs` list into a small rolling history and a
# week-over-week trend summary — no new scraping, just arithmetic on data
# already collected above.
#
# HISTORY_FILE holds one snapshot per calendar date, pruned to the last
# HISTORY_RETENTION_DAYS so the file doesn't grow forever. Each snapshot
# is intentionally small: just counts, not full job records (the feed.xml
# already carries the full detail for that).
#
# PULSE_FILE is the derived output — today's numbers plus the deltas vs.
# 7 days ago (category mix shift, remote/hybrid/onsite mix shift, and
# any company appearing today that wasn't present a week ago). This is
# the file the newsletter pipeline should read for the "Hiring Pulse"
# section; it doesn't need to know anything about how history is stored.
#
# Both files are plain JSON, committed to the repo the same way
# seen_jobs.json already is — no new infrastructure.
# ─────────────────────────────────────────────

def load_history() -> dict:
    if not os.path.exists(HISTORY_FILE):
        return {}
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        log.warning("Could not read %s, starting fresh: %s", HISTORY_FILE, e)
        return {}


def build_snapshot() -> dict:
    by_category, by_location_type = {}, {}
    companies = set()

    for j in jobs:
        by_category[j["category"]] = by_category.get(j["category"], 0) + 1
        by_location_type[j["location"]] = by_location_type.get(j["location"], 0) + 1
        companies.add(j["company"])

    return {
        "total": len(jobs),
        "by_category": by_category,
        "by_location_type": by_location_type,
        "companies": sorted(companies),
    }


def save_history(history: dict) -> dict:
    today = str(date.today())
    history[today] = build_snapshot()

    cutoff = date.today() - timedelta(days=HISTORY_RETENTION_DAYS)
    history = {
        d: snap for d, snap in history.items()
        if datetime.strptime(d, "%Y-%m-%d").date() >= cutoff
    }

    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, indent=2)

    return history


def pct_change(current: int, previous: int) -> float:
    if previous == 0:
        return 0.0
    return round((current - previous) / previous * 100, 1)


def build_pulse(history: dict) -> dict:
    today = str(date.today())
    today_snap = history.get(today, build_snapshot())
    week_ago_key = str(date.today() - timedelta(days=7))
    week_ago_snap = history.get(week_ago_key)
    if not week_ago_snap:
        # A late run can skip a date; use the closest earlier one (up to 10 days back).
        for back in (8, 9, 10):
            week_ago_snap = history.get(str(date.today() - timedelta(days=back)))
            if week_ago_snap:
                break

    pulse = {
        "date": today,
        "total_jobs": today_snap["total"],
        "has_comparison": week_ago_snap is not None,
    }

    if not week_ago_snap:
        # First week running this — nothing to compare against yet.
        log.info("Hiring Pulse: no snapshot from %s yet, skipping trend comparison", week_ago_key)
        with open(PULSE_FILE, "w", encoding="utf-8") as f:
            json.dump(pulse, f, indent=2)
        return pulse

    pulse["total_change_pct"] = pct_change(today_snap["total"], week_ago_snap["total"])

    # Category trends: current count, prior count, and the delta, sorted
    # by biggest mover first so the newsletter can just take the top N.
    all_categories = set(today_snap["by_category"]) | set(week_ago_snap["by_category"])
    category_trends = []
    for cat in all_categories:
        current = today_snap["by_category"].get(cat, 0)
        prior = week_ago_snap["by_category"].get(cat, 0)
        category_trends.append({
            "category": cat,
            "current": current,
            "prior": prior,
            "change": current - prior,
        })
    category_trends.sort(key=lambda c: c["change"], reverse=True)
    pulse["category_trends"] = category_trends

    # Remote/hybrid/onsite mix, then vs. a week ago.
    location_mix = {}
    for label in LOCATION_TYPE_LABELS.values():
        current = today_snap["by_location_type"].get(label, 0)
        prior = week_ago_snap["by_location_type"].get(label, 0)
        location_mix[label] = {"current": current, "prior": prior, "change": current - prior}
    pulse["location_mix"] = location_mix

    # New employers: companies with postings today that had none a week ago.
    new_companies = sorted(set(today_snap["companies"]) - set(week_ago_snap["companies"]))
    pulse["new_companies"] = new_companies

    with open(PULSE_FILE, "w", encoding="utf-8") as f:
        json.dump(pulse, f, indent=2)

    log.info("Hiring Pulse: %d jobs (%+.1f%% vs last week), %d new employer(s)",
              pulse["total_jobs"], pulse["total_change_pct"], len(new_companies))

    return pulse


# ─────────────────────────────────────────────
# Run pipeline
# ─────────────────────────────────────────────

fetch_greenhouse()
fetch_lever()
fetch_ashby()
fetch_rippling()
fetch_workable()
fetch_workday()
fetch_hrmdirect()

# ─────────────────────────────────────────────
# Build XML feed
# ─────────────────────────────────────────────

log.info("Total jobs after filtering: %d", len(jobs))

root = ET.Element("jobs")
root.set("generated", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
root.set("count", str(len(jobs)))

for job in jobs:
    el = ET.SubElement(root, "job")
    for k, v in job.items():
        ET.SubElement(el, k).text = str(v)

xml_str = minidom.parseString(
    '<?xml version="1.0" encoding="UTF-8"?>' +
    ET.tostring(root, encoding="unicode")
).toprettyxml(indent="  ")

with open("feed.xml", "w", encoding="utf-8") as f:
    f.write(xml_str)

log.info("Written -> feed.xml")

# ─────────────────────────────────────────────
# Hiring Pulse — write history + trend summary
# ─────────────────────────────────────────────

_history = load_history()
_history = save_history(_history)
build_pulse(_history)

log.info("Written -> %s, %s", HISTORY_FILE, PULSE_FILE)
