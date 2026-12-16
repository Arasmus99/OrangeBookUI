import io
import re
import time
import zipfile
import unicodedata
from datetime import datetime

import ftfy
import pandas as pd
import requests
import streamlit as st
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"}
TIMEOUT = 30  # seconds per request
FIRST_YEAR = 2021
ORANGE_BOOK_URL = "https://www.fda.gov/media/76860/download?attachment"
RETRYABLE = {429, 500, 502, 503, 504}

OUTPUT_COLUMNS = [
    "Drug Name", "Active Ingredient", "Approval Date", "Patent Number",
    "Issue Date", "Expiration Date", "PED Expiration", "DS", "DP",
    "SF", "Crystalline", "Amorphous", "Salt", "Cocrystal", "No XRPD", "No Data",
    "Form Evidence", "Crystalline Claims",
    "NDA Holder", "Assignee", "Lookup Status", "Google Patents",
]
FLAG_COLUMNS = ["SF", "Crystalline", "Amorphous", "Salt", "Cocrystal", "No XRPD", "No Data"]


# ---------------------------------------------------------------------------
# Logging: lines appear in Streamlit Cloud's "Manage app" log panel
# ---------------------------------------------------------------------------

def memory_mb():
    """Current memory use of this process in MB (Linux), or None."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        return None


def log(message):
    print(f"[orangebook {datetime.now():%H:%M:%S} | {memory_mb()} MB] {message}", flush=True)


# ---------------------------------------------------------------------------
# Web requests
# ---------------------------------------------------------------------------

def _get(url, retries=3):
    """GET with a timeout, retrying timeouts, rate limits and server errors."""
    last_error = None
    for attempt in range(retries):
        try:
            response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        except requests.RequestException as e:
            last_error = e
        else:
            if response.status_code == 200:
                return response
            last_error = requests.HTTPError(f"HTTP {response.status_code}")
            if response.status_code not in RETRYABLE:
                break
        if attempt < retries - 1:
            time.sleep(2 ** attempt)
    raise last_error


# ---------------------------------------------------------------------------
# FDA novel approvals and Orange Book
# ---------------------------------------------------------------------------

def scrape_fda_novel_approvals(year):
    last_year = datetime.now().year
    if not FIRST_YEAR <= year <= last_year:
        raise ValueError(f"Year must be between {FIRST_YEAR} and {last_year}.")
    url = f"https://www.fda.gov/drugs/novel-drug-approvals-fda/novel-drug-approvals-{year}"
    soup = BeautifulSoup(_get(url).content, "html.parser")
    table = soup.find("table")
    if table is None:
        raise ValueError(f"No approvals table found on FDA's {year} page.")
    # pandas 3 no longer accepts a literal HTML string; wrap it in StringIO
    fda_df = pd.read_html(io.StringIO(str(table)))[0]
    fda_df.columns = [" ".join(str(col).split()) for col in fda_df.columns]
    if "Drug Name" not in fda_df.columns:
        raise ValueError(f"FDA's {year} table has no 'Drug Name' column (found: {list(fda_df.columns)}).")
    if "Approval Date" not in fda_df.columns:
        fda_df["Approval Date"] = None
    return fda_df.dropna(subset=["Drug Name"])


def normalize(text):
    """Matching key: the name without parentheticals, lowercase letters and digits only.

    The Orange Book adds qualifiers that FDA's approvals list leaves out, such as
    "LIFYORLI (COPACKAGED)" or "ALSUMA (AUTOINJECTOR)"; dropping the parenthetical
    lets those match.
    """
    text = re.sub(r"\([^)]*\)", " ", str(text))
    return re.sub(r"[^a-z0-9]", "", text.lower())


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def load_orange_book():
    """Download the Orange Book once a day and read it in memory (no files on disk)."""
    response = _get(ORANGE_BOOK_URL)
    with zipfile.ZipFile(io.BytesIO(response.content)) as z:
        names = {name.lower(): name for name in z.namelist()}
        read = lambda name: pd.read_csv(z.open(names[name]), sep="~", dtype=str, encoding_errors="replace")
        products_df = read("products.txt")
        patents_df = read("patent.txt")
    for df in (products_df, patents_df):
        df["Appl_No"] = df["Appl_No"].astype(str).str.strip()
        df["Product_No"] = df["Product_No"].astype(str).str.strip()
    for col in ("Drug_Substance_Flag", "Drug_Product_Flag"):
        patents_df[col] = patents_df[col].fillna("").str.strip().str.upper().eq("Y")
    patents_df["Patent_No"] = patents_df["Patent_No"].astype(str).str.strip()
    # Pediatric exclusivity is listed as a repeat row with "*PED" after the patent number
    patents_df["PED"] = patents_df["Patent_No"].str.upper().str.endswith("*PED")
    patents_df["Patent_No"] = patents_df["Patent_No"].str.replace(r"\*PED$", "", regex=True, flags=re.I)
    return products_df, patents_df


# ---------------------------------------------------------------------------
# Solid-form classification of claim text
# ---------------------------------------------------------------------------

# Salt names that almost never appear in claims except as a drug's own salt form.
# A bare mention ("vortioxetine hydrobromide") is enough to flag.
# Multiplicity prefixes are matched automatically: dihydrochloride, ditosylate, hemifumarate...
SPECIFIC_SALT_NAMES = [
    "hydrochloride", "hydrobromide", "hydroiodide", "bisulfate", "hydrogen sulfate",
    "mesylate", "mesilate", "methanesulfonate", "esylate", "esilate", "ethanesulfonate",
    "edisylate", "besylate", "besilate", "benzenesulfonate", "tosylate", "tosilate",
    "toluenesulfonate", "methylbenzenesulfonate", "napsylate", "napadisylate", "naphthalenesulfonate", "camsylate",
    "camphorsulfonate", "isethionate", "fumarate", "maleate", "tartrate", "bitartrate",
    "oxalate", "malonate", "pamoate", "embonate", "xinafoate", "hippurate", "orotate",
    "mandelate", "trifluoroacetate", "lactobionate", "gluceptate", "estolate", "polistirex",
    "benzathine",
]
# Names that also appear as excipients, buffers or counterions in formulation claims
# (sodium stearyl fumarate, magnesium stearate, phosphate buffer, HPMC acetate succinate...).
# These flag only when tied to the word "salt" ("sodium salt", "the salt is the citrate").
COMMON_ION_NAMES = [
    "sodium", "potassium", "calcium", "magnesium", "lithium", "zinc", "ammonium", "choline",
    "lysine", "arginine", "meglumine", "tromethamine", "diethylamine", "olamine", "chloride",
    "sulfate", "sulphate", "phosphate", "acetate", "citrate", "lactate", "succinate", "malate",
    "gluconate", "benzoate", "salicylate", "nitrate", "stearate", "adipate", "aspartate",
    "glutamate", "formate", "propionate", "carbonate", "bicarbonate",
]
ALL_SALT_NAMES = SPECIFIC_SALT_NAMES + COMMON_ION_NAMES
_PREFIX = r"(?:mono|di|tri|tetra|hemi|sesqui|bis)?"
_SPECIFIC = _PREFIX + "(?:" + "|".join(SPECIFIC_SALT_NAMES) + ")"
_ANY = _PREFIX + "(?:" + "|".join(ALL_SALT_NAMES) + ")"

# (pattern, salt name starts the match) -- when True, the word just before the match is the
# compound the salt belongs to, and is checked against other drugs' names.
SALT_PATTERNS = [
    (rf"\b{_ANY}\s+salt\b", True),                                         # "sodium salt", "fumarate salt" (plural "calcium salts" is a class, not a form)
    (rf"\bsalts?\s+(?:is|are|being|which is)\s+(?:a|an|the)?\s*{_ANY}\b", False),  # "the salt is the citrate"
    (r"\b[\w\-]+\s+acid\s+(?:addition\s+)?salts?\b", False),                 # "maleic acid salt"
    (r"\bsalts?\s+of\b[^.;]{0,150}?\bwith\s+[\w\-]+(?:\s+[\w\-]+)?\s+acid\b", False),  # "salt of X with fumaric acid"
    (rf"\b{_SPECIFIC}\b", True),                                            # bare specific name
]
BARE_NAME_PATTERN = len(SALT_PATTERNS) - 1
NAMED_SALT_PATTERN = 0
# Checked against the end of each hit (the hit plus a few preceding words)
SALT_EXCLUSIONS = [
    r"stearyl\s+fumarate",  # sodium stearyl fumarate (tablet lubricant)
    # generic boilerplate: "pharmaceutically acceptable acid addition salt", "an acid salt"
    r"\b(?:acceptable|suitable|physiologically|pharmaceutical|inorganic|organic|mineral|"
    r"an?|the|or|and|its|thereof)\s+acid\s+(?:addition\s+)?salts?",
]
# Words in Orange Book ingredient names that are not drug names
_NOT_DRUG_WORDS = {
    "acid", "water", "anhydrous", "hydrate", "monohydrate", "dihydrate", "trihydrate",
    "hemihydrate", "sesquihydrate", "hydrochloric", "sulfuric", "phosphoric", "kit",
    "complex", "extended", "release", "injection", "oral", "topical",
    # inorganic and ester words that follow a drug name or a metal ("MAGNESIUM HYDROXIDE",
    # "TESTOSTERONE CYPIONATE") and never name a drug themselves
    "hydroxide", "oxide", "dioxide", "peroxide", "bromide", "iodide", "fluoride", "sulfide",
    "carbamate", "cypionate", "enanthate", "palmitate", "undecanoate", "valerate", "propionate",
    "dipropionate", "butyrate", "decanoate", "acetonide", "hyclate", "hydrate",
}
_SALT_WORD = re.compile(rf"^{_ANY}$", re.I)


def drug_name_words(ingredients):
    """Drug names from Orange Book ingredient strings.

    Takes the first real word of each ingredient ("METFORMIN HYDROCHLORIDE; SITAGLIPTIN
    PHOSPHATE" -> metformin, sitagliptin), skipping salt words ("SODIUM OXYBATE" -> oxybate).
    Later words are usually salts or esters ("CHLORPHENESIN CARBAMATE", "TESTOSTERONE
    CYPIONATE") and are not drug names.
    """
    words = set()
    for ingredient in ingredients:
        for component in re.split(r"[;,]", str(ingredient).lower()):
            for word in re.findall(r"[a-z][a-z\-]+", component):
                if word in _NOT_DRUG_WORDS or _SALT_WORD.match(word):
                    continue
                if len(word) >= 5:
                    words.add(word)
                break  # only the first real word of each ingredient
    return words


GENERIC_SALT = r"\bsalts?\b"

CRYSTALLINE_PATTERNS = [
    r"(?<!non-)(?<!non )\bcrystalline\b",  # word boundary skips "microcrystalline cellulose"
    r"\bcrystal(?:line)?\s+forms?\b",
    r"\bpolymorph(?:s|ic)?\b",
    r"\bco-?crystals?\b",
    r"\bx-?ray\s+powder\s+diffraction\b",
    r"\b(?:xrpd|pxrd)\b",
    r"\b(?:2|two)\s*-?\s*(?:θ|theta)\b",
]
# A cocrystal is also crystalline, so these phrases set both flags
COCRYSTAL_PATTERNS = [
    r"\bco-?crystal(?:s|line)?\b",
    r"\bco-?former\b",
]
AMORPHOUS_PATTERNS = [
    r"\bamorphous\b(?!\s+(?:silica|silicon|colloidal))",  # skip amorphous silica excipient
    r"\bnon[\s-]?crystalline\b",
    r"\b(?:solid|spray[\s-]dried)\s+dispersions?\b",
]


def _context(text, m):
    """The match plus a few preceding words, so the reviewer sees what it attaches to."""
    start = text.rfind(" ", 0, max(0, m.start() - 25)) + 1
    return " ".join(text[start:m.end()].split())


def _find(patterns, text, exclusions=()):
    hits = []
    for pattern in patterns:
        for m in re.finditer(pattern, text, flags=re.I):
            context = _context(text, m)
            if not any(re.search(rf"(?:{ex})$", context, flags=re.I) for ex in exclusions):
                hits.append(context)
    return hits


# Forms of a compound that genus claims list together: "a pharmaceutically acceptable salt,
# enantiomer, polymorph, solvate, hydrate, or prodrug thereof"
_FORM_WORD = (r"(?:salts?|solvates?|hydrates?|prodrugs?|enantiomers?|stereoisomers?|diastereo(?:iso)?mers?|"
              r"tautomers?|isomers?|esters?|n-oxides?|metabolites?|clathrates?|derivatives?|co-?crystals?|"
              r"polymorphs?|complex(?:es)?|chelates?|analogs?|isotopologues?|racemates?|"
              r"(?:amorphous|crystalline|crystal)\s+forms?)")
_LIST_SEP = r"(?:,\s*(?:and/or|or|and)?|\band/or\b|\bor\b|\band\b)\s*(?:an?\s+|the\s+|any\s+)?"
_LISTED_BEFORE = re.compile(rf"\b{_FORM_WORD}\s*{_LIST_SEP}$", re.I)
_LISTED_AFTER = re.compile(rf"^(?:s|ic)?\s*{_LIST_SEP}{_FORM_WORD}\b", re.I)
_BOILERPLATE_AFTER = re.compile(r"\bthereof\b", re.I)
_BOILERPLATE_BEFORE = re.compile(r"\b(?:its|their|(?:pharmaceutically|physiologically)\s+acceptable)\b", re.I)


def _in_form_list(text, start, end):
    """True when a crystalline term is one item in a list of forms of a compound.

    "salt, or a cocrystal thereof" and "solvate, hydrate, co-crystal, clathrate, or polymorph
    thereof" are genus boilerplate, not a claimed crystalline form. The neighboring item must
    sit right next to the term, so "a crystalline form of X, or a salt thereof" still counts,
    and the list must read as boilerplate ("thereof" after it, or "its" or "pharmaceutically
    acceptable" before it), so "a crystalline salt or co-crystal of X" still counts.
    """
    if not (_LISTED_BEFORE.search(text[max(0, start - 60):start]) or _LISTED_AFTER.match(text[end:end + 60])):
        return False
    return bool(_BOILERPLATE_AFTER.search(text[end:end + 150])
                or _BOILERPLATE_BEFORE.search(text[max(0, start - 100):start]))


def _find_forms(patterns, text):
    """Crystalline phrases as (claimed, listed): listed phrases are items in a list of forms."""
    claimed, listed = [], []
    for pattern in patterns:
        for m in re.finditer(pattern, text, flags=re.I):
            (listed if _in_form_list(text, m.start(), m.end()) else claimed).append(_context(text, m))
    return claimed, listed


# Any salt-like name, for counting how many appear together in one clause
_SALT_TOKEN = re.compile(rf"\b{_ANY}\b|\b[\w\-]*sulfonate\b|\b\w+ic\s+acid\b", re.I)
_LIST_CUE = re.compile(r"selected\s+from|group\s+consisting\s+of|one\s+or\s+more\s+of", re.I)


def _is_salt_list(text, m):
    """True when the salt name sits in a list of salts rather than naming one salt.

    Looks at the clause around the match (bounded by "." or ";" followed by a space):
    three or more different salt names, or two after "selected from" / "group consisting
    of", read as a list, typical of genus boilerplate such as "wherein the salt is
    selected from hydrochloride, mesylate, tosylate, ...".
    """
    starts = [b.end() for b in re.finditer(r"[.;](?=\s)", text[:m.start()])]
    start = starts[-1] if starts else 0
    stop = re.search(r"[.;](?=\s|$)", text[m.end():])
    clause = text[start:m.end() + (stop.start() if stop else len(text))]
    names = {t.group(0).lower() for t in _SALT_TOKEN.finditer(clause)}
    return len(names) >= 3 or (len(names) >= 2 and bool(_LIST_CUE.search(clause)))


_CONNECTORS = {"and", "or", "the", "a", "an", "of", "is", "are", "as", "its", "wherein", "from", "with",
               "said", "which", "selected", "comprising", "consisting", "group", "be", "being", "to", "in"}


def _names_a_compound(text, m):
    """For a bare salt name, True when the word right before it looks like a compound.

    "zongertinib ethanesulfonate" and "...benzamide hydrochloride" name a salt. The same
    word after an item marker or a comma ("(v) 4-methylbenzenesulfonate, ethanesulfonate;")
    is a substituent option, and after a word ending in -yl ("propyl 4-methylbenzenesulfonate")
    it is an ester; neither is a salt.
    """
    token_start = text.rfind(" ", 0, m.start()) + 1       # include locants like "4-methyl"
    if re.search(r"[)\]}]", text[token_start:m.start()]):
        return False  # "...methyl]benzenesulfonate": the tail of a longer chemical name
    before = text[:token_start].rstrip().rsplit(" ", 1)[-1] if text[:token_start].strip() else ""
    if not before or before[-1] in ",;:(":
        return False
    if re.fullmatch(r"\(?[a-z0-9]{1,5}\)|[ivxlc]+\)|[a-z]\)", before, flags=re.I):   # (v), (a), (12), iv)
        return False
    word = before.rstrip(".").lower()
    if word in _CONNECTORS or word.endswith("yl") or word.isdigit():   # isdigit: a claim number "12."
        return False
    return True


def _find_salts(text):
    """Salt hits as (phrase, word just before the salt name or "", part of a list of salts)."""
    hits = []
    for index, (pattern, name_first) in enumerate(SALT_PATTERNS):
        for m in re.finditer(pattern, text, flags=re.I):
            if index == BARE_NAME_PATTERN and not _names_a_compound(text, m):
                continue
            context = _context(text, m)
            if any(re.search(rf"(?:{ex})$", context, flags=re.I) for ex in SALT_EXCLUSIONS):
                continue
            # Up to three plain words before the salt name ("tenofovir disoproxil fumarate"),
            # stopping at punctuation, a connector or chemical nomenclature, so that
            # "...phenyl]carbamate hydrochloride" stays this drug's salt
            before = []
            if name_first:
                token_start = text.rfind(" ", 0, m.start()) + 1
                for word in reversed(text[max(0, token_start - 120):token_start].split()[-3:]):
                    clean = word.lower()
                    if not re.fullmatch(r"[a-z][a-z\-]*", clean) or clean in _CONNECTORS:
                        break
                    before.append(clean)
            in_list = _is_salt_list(text, m)
            if index == NAMED_SALT_PATTERN and text[:m.start()].rstrip().endswith(","):
                in_list = True  # "..., calcium salt, ..." inside a list of ingredients
            hits.append((context, " ".join(before), in_list))
    return hits


def _dedupe(items, limit=6):
    """Drop repeats and phrases already contained in a longer phrase."""
    lowered = [item.lower() for item in items]
    out = []
    for i, item in enumerate(items):
        key = lowered[i]
        if key in lowered[:i]:
            continue
        if any(key != other and key in other for other in lowered):
            continue
        out.append(item)
    return out[:limit]


# ---------------------------------------------------------------------------
# Claim by claim: crystalline forms claimed without characterizing data
# ---------------------------------------------------------------------------

# A crystalline form recited in a claim. The lookbehind skips "non-crystalline" and
# "microcrystalline"; "crystal" alone ("crystal of X") is too loose to use.
CLAIMED_CRYSTAL = re.compile(
    r"(?<![\w-])(?:crystalline|crystal\s+forms?|polymorph(?:s|ic)?|co-?crystals?)\b", re.I)
# Not a claimed form: "substantially free of crystalline material", "not crystalline"
_CRYSTAL_NEGATED = re.compile(
    r"\b(?:free\s+(?:of|from)|devoid\s+of|absence\s+of|without|not|less\s+than)\b[^.;,]{0,30}$", re.I)
# Not the drug: crystalline excipients
_CRYSTAL_EXCIPIENT = re.compile(
    r"\s+(?:mannitol|lactose|sucrose|cellulose|sorbitol|xylitol|maltitol|glucose|dextrose|silica|"
    r"sugar|trehalose|isomalt|erythritol)\b", re.I)

# Characterizing data, strongest first. X-ray covers powder and single-crystal data.
XRAY_DATA = re.compile(
    r"\bx-?ray|\bdiffract|\b(?:xrpd|pxrd|xrd|scxrd)\b|\b2\s*-?\s*(?:θ|theta)\b|°\s*2?\s*(?:θ|theta)"
    r"|\bd-?spacings?\b|\bunit\s+cell\b|\bspace\s+group\b", re.I)
OTHER_DATA = re.compile(   # spectroscopy, or a figure whose type the claim doesn't name
    r"\braman\b|\binfra-?red\b|\bft-?ir\b|\bir\s+spectr|\bcm\s*(?:-|−|⁻)\s*1\b|\bcm⁻¹"
    r"|\bnmr\b|\bnuclear\s+magnetic|\bspectr(?:um|a|oscopy)\b|\bfig(?:ure|s?\.)\s*\d", re.I)
THERMAL_DATA = re.compile(
    r"\bdsc\b|\bdifferential\s+scanning|\bendotherm|\bexotherm|\bthermogra|\bmelting\s+(?:point|onset|"
    r"temperature|range)|\bmelts?\s+at\b|\btga\b|\bthermogravimetric|\bonset\s+(?:temperature|at)\b", re.I)
DATA_LEVELS = ["No data", "Thermal only", "Other data", "XRPD"]   # weakest to strongest

_CLAIM_REF = re.compile(r"\bclaims?\s+(\d+(?:\s*(?:-|–|to|through|or|and|,)\s*(?:claims?\s+)?\d+)*)", re.I)


def _claim_parents(text):
    """Claim numbers a claim refers to: "claim 3", "any one of claims 1 to 5", "claims 2, 4 or 6"."""
    parents = set()
    for m in _CLAIM_REF.finditer(text):
        nums = [int(n) for n in re.findall(r"\d+", m.group(1))]
        parents.update(nums)
        for a, b, sep in zip(nums, nums[1:], re.findall(r"(-|–|to|through|or|and|,)", m.group(1))):
            if sep in ("-", "–", "to", "through") and 0 < b - a < 200:
                parents.update(range(a, b + 1))
    return parents


def split_claims(text):
    """[(number, text)] from the whole claims section when the page's claim markup is missing.

    A claim starts at "N. " followed by a capital letter, and only the next expected number
    counts, so figures such as "7.1, 14.2 and 21.5 °2θ" or "174 °C. 2. The" split correctly.
    """
    starts, expected = [], 1
    for m in re.finditer(r"(?<![\w.,°])(\d{1,3})\s*\.\s+(?=[A-Z(])", text):
        if int(m.group(1)) == expected:
            starts.append((expected, m.start(), m.end()))
            expected += 1
    return [(num, text[body:(starts[i + 1][1] if i + 1 < len(starts) else len(text))].strip())
            for i, (num, _, body) in enumerate(starts)]


def _claimed_crystal(text):
    """The first crystalline-form phrase in a claim with a little context, or ""."""
    for m in CLAIMED_CRYSTAL.finditer(text):
        if _CRYSTAL_NEGATED.search(text[max(0, m.start() - 45):m.start()]):
            continue
        if _CRYSTAL_EXCIPIENT.match(text, m.end()):
            continue
        if _in_form_list(text, m.start(), m.end()):
            continue
        start = text.rfind(" ", 0, max(0, m.start() - 20)) + 1
        stop = text.find(" ", min(len(text), m.end() + 45))
        return " ".join(text[start:stop if stop != -1 else len(text)].split()).rstrip(",;:.")
    return ""


def claim_records(claims):
    """One compact record per claim; the claim text itself is not kept.

    claims: [(number, text)]. Each record: [number, parent numbers, crystalline phrase or "",
    x-ray data, other data, thermal data].
    """
    return [[num, sorted(p for p in _claim_parents(text) if p < num), _claimed_crystal(text),
             bool(XRAY_DATA.search(text)), bool(OTHER_DATA.search(text)), bool(THERMAL_DATA.search(text))]
            for num, text in claims]


def _ranges(nums):
    """[1, 2, 3, 5] -> "1-3, 5"."""
    out, nums = [], sorted(nums)
    for n in nums:
        if out and n == out[-1][1] + 1:
            out[-1][1] = n
        else:
            out.append([n, n])
    return ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in out)


def classify_crystalline_claims(records):
    """Grade each claim that claims a crystalline form by the data it recites.

    A dependent claim inherits its parents' crystalline language and data. A claim that
    depends on several claims ("any one of claims 1 to 5") counts as having data only if
    every claim it depends on has it. Returns the flags and a summary by claim number.
    """
    if records is None:  # lookups cached before this column existed, or no claims found
        return {"No XRPD": None, "No Data": None, "Crystalline Claims": ""}
    resolved = {}  # number -> (claims a crystalline form, data level index, phrase)
    for num, parents, phrase, xray, other, thermal in records:
        parents = [resolved[p] for p in parents if p in resolved]
        crystal = bool(phrase) or any(p[0] for p in parents)
        own = 3 if xray else 2 if other else 1 if thermal else 0
        inherited = min((p[1] for p in parents), default=0)
        resolved[num] = (crystal, max(own, inherited), phrase or next((p[2] for p in parents if p[2]), ""))
    by_level = {level: [] for level in range(4)}
    for num, (crystal, level, _) in resolved.items():
        if crystal:
            by_level[level].append(num)
    parts = []
    for level in range(4):
        nums = by_level[level]
        if not nums:
            continue
        part = f"{DATA_LEVELS[level]}: claim{'s' if len(nums) > 1 else ''} {_ranges(nums)}"
        if level < 3:  # quote the language that needs reviewing
            phrase = resolved[nums[0]][2]
            part += f" (“{phrase}”)" if phrase else ""
        parts.append(part)
    return {
        "No XRPD": bool(by_level[0] or by_level[1] or by_level[2]),
        "No Data": bool(by_level[0]),
        "Crystalline Claims": "; ".join(parts),
    }


def extract_form_hits(claims, claim_list=None):
    """Short phrases matching solid-form language. The claims text itself is not kept.

    claim_list: [(number, text)] from the page's claim markup; split from `claims` if absent.
    """
    crystalline, crystal_list = _find_forms(CRYSTALLINE_PATTERNS, claims)
    cocrystal, cocrystal_list = _find_forms(COCRYSTAL_PATTERNS, claims)
    return {
        "crystalline": crystalline,
        "amorphous": _find(AMORPHOUS_PATTERNS, claims),
        "cocrystal": cocrystal,
        "crystal_list": crystal_list + cocrystal_list,
        "salt": _find_salts(claims),
        "generic_salt": bool(re.search(GENERIC_SALT, claims, flags=re.I)),
        "claims": claim_records(claim_list or split_claims(claims)),
    }


def classify_claims(claims, other_drugs=frozenset()):
    """Flag solid-form claim language and return the phrases that triggered each flag."""
    return classify_hits(extract_form_hits(claims), other_drugs)


def classify_hits(hits, other_drugs=frozenset()):
    """Turn extracted phrases into flags and evidence.

    other_drugs: names of marketed drugs other than the patent's own drug. A salt named
    right after one of them ("metformin hydrochloride") is reported but not flagged.
    """
    crystalline, amorphous = hits["crystalline"], hits["amorphous"]
    cocrystal = hits.get("cocrystal", [])  # missing from lookups cached before this column existed
    if cocrystal:  # report cocrystal phrases once, under Cocrystal
        crystalline = [p for p in crystalline if not re.search(r"co-?crystal", p, flags=re.I)]
    salt, other_salt, listed = [], [], []
    for hit in hits["salt"]:
        phrase, before, in_list = (tuple(hit) + (False,))[:3]  # older cached entries have no list flag
        if any(word in other_drugs for word in before.split()):
            other_salt.append(phrase)
        elif in_list:
            listed.append(phrase)
        else:
            salt.append(phrase)
    evidence = []
    for label, phrases in (("Crystalline", crystalline), ("Amorphous", amorphous), ("Cocrystal", cocrystal),
                           ("Crystalline form in a list, not flagged", hits.get("crystal_list", [])),
                           ("Salt", salt),
                           ("Salt list, not flagged", listed),
                           ("Other drug's salt, not flagged", other_salt)):
        if phrases:
            evidence.append(f"{label}: " + " | ".join(_dedupe(phrases)))
    if not salt and not other_salt and not listed and hits["generic_salt"]:
        evidence.append("Salt: generic language only")
    return {
        "Crystalline": bool(crystalline or cocrystal),
        "Amorphous": bool(amorphous),
        "Salt": bool(salt),
        "Cocrystal": bool(cocrystal),
        "SF": bool(crystalline or amorphous or salt or cocrystal),
        "Form Evidence": "; ".join(evidence),
        **classify_crystalline_claims(hits.get("claims")),
    }


# ---------------------------------------------------------------------------
# Google Patents
# ---------------------------------------------------------------------------

def clean_claims(text):
    text = ftfy.fix_text(text)
    for dash in ["‐", "‑", "‒", "–", "—", "−"]:
        text = text.replace(dash, "-")
    return unicodedata.normalize("NFKC", text)


def _issue_date(soup):
    """Grant date as YYYY-MM-DD, or "" if the page does not show one."""
    found = None
    # 1. Timeline event of type "granted"
    for event in soup.find_all(attrs={"itemprop": "events"}):
        kind = event.find(attrs={"itemprop": "type"})
        when = event.find("time", attrs={"itemprop": "date"})
        if kind and when and kind.get_text(strip=True).lower() == "granted":
            found = when.get("datetime") or when.get_text(strip=True)
            break
    # 2. Dublin Core issue-date meta tag
    if not found:
        meta = soup.find("meta", attrs={"name": "DC.date", "scheme": "issue"})
        found = meta.get("content") if meta else None
    # 3. A granted document (kind B1/B2): its publication date is the issue date
    if not found:
        number = soup.find(attrs={"itemprop": "publicationNumber"})
        when = soup.find("time", attrs={"itemprop": "publicationDate"})
        if number and when and re.search(r"B\d$", number.get_text(strip=True)):
            found = when.get("datetime") or when.get_text(strip=True)
    date = pd.to_datetime(found, errors="coerce") if found else pd.NaT
    return "" if pd.isna(date) else date.strftime("%Y-%m-%d")


def _claims_from_markup(claims_block):
    """[(number, text)] from Google Patents' claim markup (<div class="claim" num="00001">).

    Returns [] when the markup is missing or unnumbered, and the caller splits the text instead.
    """
    out = []
    for tag in claims_block.find_all("div", class_="claim", attrs={"num": True}):
        try:
            num = int(tag["num"])
        except ValueError:
            return []
        text = clean_claims(tag.get_text(separator=" ", strip=True))
        out.append((num, re.sub(r"^\d+\s*\.\s*", "", text)))
    nums = [n for n, _ in out]
    return out if nums and nums == sorted(set(nums)) else []


@st.cache_data(ttl=7 * 24 * 3600, max_entries=5000, show_spinner=False)
def _lookup_patent(patent_number):
    """Fetch one Google Patents page and keep only the fields the app uses.

    Classifier version 3. Change this number whenever extract_form_hits changes: lookups are
    cached by this function's source, so editing it makes the app re-read every patent.

    The claims are read once for solid-form phrases and then discarded; only the
    assignee, issue date and matched phrases are cached. Raises on failure, so
    failures are not cached.
    """
    time.sleep(1)  # pace uncached requests to avoid Google rate limits
    response = _get(f"https://patents.google.com/patent/US{patent_number}/en")
    try:
        soup = BeautifulSoup(response.content, "lxml")
    except Exception:
        soup = BeautifulSoup(response.content, "html.parser")
    issued = _issue_date(soup)
    assignee_tag = soup.find("dd", itemprop="assigneeCurrent") or soup.find("dd", itemprop="assigneeOriginal")
    assignee = assignee_tag.get_text(strip=True) if assignee_tag else "Unknown"
    claims_block = soup.find("section", itemprop="claims")
    claims = clean_claims(claims_block.get_text(separator=" ", strip=True)) if claims_block else ""
    claims = re.sub(r"^claims\s*(?:\(\d+\))?\s*:?\s*", "", claims, flags=re.I)  # drop "Claims (20)" header
    claim_list = _claims_from_markup(claims_block) if claims_block else []
    soup.decompose()
    return {"Assignee": assignee, "Issue Date": issued,
            "hits": extract_form_hits(claims, claim_list) if claims else None}


def parse_patent_google(patent_number, other_drugs=frozenset()):
    blank = {flag: None for flag in FLAG_COLUMNS}
    try:
        page = _lookup_patent(patent_number)
    except Exception as e:
        log(f"US{patent_number}: lookup failed ({e})")
        return {**blank, "Form Evidence": "", "Crystalline Claims": "", "Assignee": "", "Issue Date": "",
                "Lookup Status": f"Failed: {e}"}
    found = {"Assignee": page["Assignee"], "Issue Date": page["Issue Date"]}
    if page["hits"] is None:
        return {**blank, "Form Evidence": "", "Crystalline Claims": "", **found,
                "Lookup Status": "No claims found on Google Patents"}
    return {**classify_hits(page["hits"], other_drugs), **found, "Lookup Status": "OK"}


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def generate_merged_df(year, progress=None):
    """One row per (novel drug, Orange Book patent) for FDA approvals in `year`.

    df.attrs["not_in_orange_book"]: approvals with no Orange Book product (usually biologics).
    df.attrs["no_patents_listed"]: approvals in the Orange Book with no listed patents.
    """
    log(f"{year}: start")
    fda_df = scrape_fda_novel_approvals(year)
    log(f"{year}: FDA table read ({len(fda_df)} approvals)")
    products_df, patents_df = load_orange_book()
    log(f"{year}: Orange Book loaded")

    fda = fda_df[["Drug Name", "Approval Date"]].copy()
    fda["key"] = fda["Drug Name"].map(normalize)
    products = products_df.assign(key=products_df["Trade_Name"].map(normalize))
    matched = products.merge(fda, on="key", how="inner")
    merged = matched.merge(patents_df, on=["Appl_No", "Product_No"], how="inner")

    not_in_ob = sorted(set(fda["Drug Name"]) - set(matched["Drug Name"]))
    no_patents = sorted(set(matched["Drug Name"]) - set(merged["Drug Name"]))

    # Collapse strengths, use codes and *PED repeats to one row per drug + patent
    merged["base_exp"] = merged["Patent_Expire_Date_Text"].where(~merged["PED"])
    merged["ped_exp"] = merged["Patent_Expire_Date_Text"].where(merged["PED"])
    result = (
        merged.groupby(["Drug Name", "Patent_No"], sort=False)
        .agg(**{
            "Active Ingredient": ("Ingredient", "first"),
            "Approval Date": ("Approval Date", "first"),
            "Expiration Date": ("base_exp", "first"),
            "PED Expiration": ("ped_exp", "first"),
            "DS": ("Drug_Substance_Flag", "any"),
            "DP": ("Drug_Product_Flag", "any"),
            "NDA Holder": ("Applicant_Full_Name", "first"),
        })
        .reset_index()
        .rename(columns={"Patent_No": "Patent Number"})
    )

    # Every marketed drug's name, so salts of other drugs named in claims can be set aside
    all_drug_words = drug_name_words(products_df["Ingredient"].dropna().unique())
    patents = list(result["Patent Number"].unique())
    lookups = {}
    for i, patent in enumerate(patents, start=1):
        if progress:
            progress(i, len(patents), patent)
        if i == 1 or i % 25 == 0 or i == len(patents):
            log(f"{year}: patent {i} of {len(patents)} (US{patent})")
        own_words = drug_name_words(result.loc[result["Patent Number"] == patent, "Active Ingredient"])
        lookups[patent] = parse_patent_google(patent, frozenset(all_drug_words - own_words))
    for field in FLAG_COLUMNS + ["Form Evidence", "Crystalline Claims", "Assignee", "Issue Date", "Lookup Status"]:
        result[field] = result["Patent Number"].map(lambda p: lookups[p][field])
    for field in FLAG_COLUMNS:
        result[field] = result[field].astype("boolean")
    result["Google Patents"] = "https://patents.google.com/patent/US" + result["Patent Number"] + "/en"

    result = result.reindex(columns=OUTPUT_COLUMNS)
    log(f"{year}: done ({len(result)} rows)")
    result.attrs["not_in_orange_book"] = not_in_ob
    result.attrs["no_patents_listed"] = no_patents
    return result
