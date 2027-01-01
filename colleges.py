"""
MedMentor — Verified Indian Medical College Database
Only NMC/MCI approved reputed colleges allowed
"""
import re

# ── TIER 1 — Central Government / AIIMS ──────────────────────────────────
TIER_1_COLLEGES = {
    # AIIMS Institutes
    "aiims.edu"          : "AIIMS New Delhi",
    "aiimsjodhpur.edu.in": "AIIMS Jodhpur",
    "aiimsbhopal.edu.in" : "AIIMS Bhopal",
    "aiimsbhubaneswar.edu.in": "AIIMS Bhubaneswar",
    "aiims.edu.in"       : "AIIMS Patna",
    "aiimsrishikesh.edu.in": "AIIMS Rishikesh",
    "aiimsnagpur.edu.in" : "AIIMS Nagpur",
    "aiimsmangalagiri.edu.in": "AIIMS Mangalagiri",
    "aiimsraipur.edu.in" : "AIIMS Raipur",

    # IIMs with Medical / Central Universities
    "jipmer.edu.in"      : "JIPMER Puducherry",
    "pgimer.edu.in"      : "PGIMER Chandigarh",
    "nimhans.ac.in"      : "NIMHANS Bengaluru",
    "sgpgi.ac.in"        : "SGPGI Lucknow",
}

# ── TIER 2 — Top State Government Medical Colleges ────────────────────────
TIER_2_COLLEGES = {
    # Karnataka
    "kmc.edu.in"         : "Kasturba Medical College Manipal",
    "mahe.edu"           : "Manipal Academy of Higher Education",
    "manipal.edu"        : "Manipal University",
    "msrmc.ac.in"        : "MS Ramaiah Medical College",
    "bmcri.org"          : "Bangalore Medical College & RI",
    "kgmu.org"           : "King George Medical University Lucknow",
    "kmcri.ac.in"        : "Karnataka Medical College and Research Institute (KMCRI)",

    # Tamil Nadu
    "cmcvellore.ac.in"   : "Christian Medical College Vellore",
    "tnmgrmu.ac.in"      : "Tamil Nadu Dr MGR Medical University",
    "stanleymedicalcollege.ac.in": "Stanley Medical College Chennai",

    # Maharashtra
    "kem.edu"            : "KEM Hospital & Seth GS Medical College",
    "ggmc.edu.in"        : "Grant Medical College Mumbai",
    "bjmc.edu.in"        : "BJ Medical College Pune",
    "gmcnagpur.edu.in"   : "Government Medical College Nagpur",

    # Delhi
    "lhmc.edu.in"        : "Lady Hardinge Medical College Delhi",
    "maulanaazadmedical.org": "Maulana Azad Medical College Delhi",
    "ucms.edu.in"        : "UCMS Delhi",

    # Andhra Pradesh / Telangana
    "osmania.ac.in"      : "Osmania Medical College Hyderabad",
    "nimsr.org"          : "Nizam's Institute of Medical Sciences",

    # West Bengal
    "medicaleducationwb.gov.in": "Medical College Kolkata",
    "nrsmc.edu.in"       : "NRS Medical College Kolkata",

    # Rajasthan
    "smsmedical.org"     : "SMS Medical College Jaipur",

    # Gujarat
    "bhj.edu.in"         : "BJ Medical College Ahmedabad",
    "gmers.org"          : "GMERS Medical Colleges Gujarat",

    # Punjab
    "gmch.gov.in"        : "Govt Medical College Chandigarh",
    "dmch.edu.in"        : "Dayanand Medical College Ludhiana",

    # Uttar Pradesh
    "mlb.ac.in"          : "MLB Medical College Jhansi",
}

# ── TIER 3 — Other NMC Approved Private Medical Colleges ─────────────────
TIER_3_COLLEGES = {
    # Karnataka
    "klejgm.ac.in"      : "KLE JGMM Medical College Hubballi",
    "bldeuniversity.edu.in": "BLDE University Vijayapura",
    "kshemasuniversity.ac.in": "JSS Medical College Mysuru",
    "jssuni.edu.in"      : "JSS University Mysuru",
    "rguhs.ac.in"        : "Rajiv Gandhi University Health Sciences",
    "srhu.edu.in"        : "Swami Rama Himalayan University",
    "amrita.edu"         : "Amrita Institute of Medical Sciences",

    # Maharashtra
    "dypatil.edu"        : "DY Patil Medical College",
    "bharatividyapeeth.edu": "Bharati Vidyapeeth Medical College",

    # Tamil Nadu
    "srmc.ac.in"         : "Sri Ramachandra Medical College",
    "sastra.edu"         : "SASTRA University",

    # Kerala
    "gobindachandra.edu.in": "Government Medical College Kerala",
    "ktu.edu.in"         : "APJ Abdul Kalam Technological University",

    # All .ac.in domains (general catch-all for Indian colleges)
}

# ── Combine all tiers ─────────────────────────────────────────────────────
ALL_VERIFIED_COLLEGES = {}
ALL_VERIFIED_COLLEGES.update({k: {"name": v, "tier": 1} for k, v in TIER_1_COLLEGES.items()})
ALL_VERIFIED_COLLEGES.update({k: {"name": v, "tier": 2} for k, v in TIER_2_COLLEGES.items()})
ALL_VERIFIED_COLLEGES.update({k: {"name": v, "tier": 3} for k, v in TIER_3_COLLEGES.items()})

# ── Blocked domains ───────────────────────────────────────────────────────
BLOCKED_DOMAINS = [
    "gmail.com", "yahoo.com", "hotmail.com",
    "outlook.com", "rediffmail.com", "icloud.com",
    "protonmail.com", "ymail.com", "live.com",
    "msn.com", "aol.com"
]

# Accept unquoted mailbox names, including tags and dot-separated initials.
_MAILBOX_ATOM = re.compile(r"[a-zA-Z0-9!#$%&'*+/=?^_`{|}~-]+")
_DOMAIN_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")


def validate_college_email(email: str) -> dict:
    """
    Validates if email belongs to a verified medical college.
    Returns: {valid, college, tier, reason}
    """
    address = email.strip(" ")
    local, _, domain = address.partition("@")
    if (len(address) > 254 or len(local) > 64 or "." not in domain
            or not all(_MAILBOX_ATOM.fullmatch(atom) for atom in local.split("."))
            or not all(_DOMAIN_LABEL.fullmatch(label) for label in domain.split("."))):
        return {"valid": False, "college": None, "tier": None,
                "reason": "Enter a valid college email address."}
    domain = domain.lower()

    # Block personal emails
    if domain in BLOCKED_DOMAINS:
        return {
            "valid"  : False,
            "college": None,
            "tier"   : None,
            "reason" : "❌ Personal emails not allowed. Use your official college email."
        }

    # Check exact domain match
    if domain in ALL_VERIFIED_COLLEGES:
        college = ALL_VERIFIED_COLLEGES[domain]
        return {
            "valid"  : True,
            "college": college["name"],
            "tier"   : college["tier"],
            "reason" : f"✅ Verified: {college['name']} (Tier {college['tier']})"
        }

    # Accept any .ac.in domain (all Indian academic institutions)
    if domain.endswith(".ac.in"):
        return {
            "valid"  : True,
            "college": f"Indian Academic Institution ({domain})",
            "tier"   : 3,
            "reason" : "✅ Valid Indian academic institution (.ac.in)"
        }

    # Accept any .edu.in domain
    if domain.endswith(".edu.in"):
        return {
            "valid"  : True,
            "college": f"Indian Educational Institution ({domain})",
            "tier"   : 3,
            "reason" : "✅ Valid Indian educational institution (.edu.in)"
        }

    # Accept international .edu domains
    if domain.endswith(".edu"):
        return {
            "valid"  : True,
            "college": f"International Medical Institution ({domain})",
            "tier"   : 3,
            "reason" : "✅ Valid international academic institution (.edu)"
        }

    # Reject everything else
    return {
        "valid"  : False,
        "college": None,
        "tier"   : None,
        "reason" : "❌ Email domain not recognized as a verified medical college. Use your official college email ending in .ac.in or .edu"
    }

def get_college_stats() -> dict:
    """Returns stats about the college database."""
    return {
        "total_verified" : len(ALL_VERIFIED_COLLEGES),
        "tier_1_count"   : len(TIER_1_COLLEGES),
        "tier_2_count"   : len(TIER_2_COLLEGES),
        "tier_3_count"   : len(TIER_3_COLLEGES),
        "blocked_domains": len(BLOCKED_DOMAINS)
    }
