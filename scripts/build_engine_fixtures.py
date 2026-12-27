"""Builds the saved mock AI answers. Run: uv run python scripts/build_engine_fixtures.py

``match`` lists words that must all appear in the input for that answer to be used.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"

Line = tuple[str, list[str]]


def person(name: str) -> Any:
    return json.loads((FIXTURES / "sample_person" / f"{name}.json").read_text(encoding="utf-8"))


def score(
    points: tuple[int, int, int, int, int],
    reasons: list[str],
    gaps: list[str] | None = None,
    check_first: list[str] | None = None,
    *,
    missing: bool = False,
    scam: list[str] | None = None,
    payment: bool = False,
    requirements: list[tuple[str, str, bool, list[str]]] | None = None,
) -> dict[str, Any]:
    names = (
        "essential_requirements",
        "relevant_experience",
        "location_and_authorization",
        "seniority",
        "preferences_and_salary",
    )
    return {
        **dict(zip(names, points, strict=True)),
        "requirements": [
            {"requirement": r, "result": result, "mandatory": mandatory, "evidence_ids": ids}
            for r, result, mandatory, ids in requirements or []
        ],
        "missing_required_qualification": missing,
        "reasons": reasons,
        "gaps": gaps or [],
        "check_first": check_first or [],
        "scam_signs": scam or [],
        "asks_for_payment": payment,
        "against_instructions": False,
    }


SCORES: dict[tuple[str, str], dict[str, Any]] = {
    ("Example Logistics", "Operations Supervisor"): score(
        (36, 22, 15, 8, 5),
        [
            "You have supervised a team of 18 across two shifts",
            "You have planned daily dispatches and reduced late ones",
            "You hold a forklift operator licence",
        ],
        ["The pay is not stated"],
        requirements=[("Five years supervising shift teams", "met", True, ["E1B1"])],
    ),
    ("Sample Stores", "Warehouse Manager"): score(
        (33, 20, 15, 7, 6),
        [
            "You have led monthly stock counts",
            "You have a Diploma in Logistics",
            "You have trained new staff",
        ],
        ["The job manages other supervisors; your profile shows direct team supervision"],
        ["Ask how many people report to this job"],
    ),
    ("Demo Delivery Co", "Fleet Operations Coordinator"): score(
        (31, 19, 15, 6, 6),
        [
            "You have planned daily routes for 25 vehicles",
            "You have worked with drivers and delivery papers",
        ],
        ["Vehicle servicing is not in your profile"],
    ),
    ("Testcase Trading", "Inventory Control Supervisor"): score(
        (29, 18, 15, 7, 5),
        ["You have led monthly stock counts", "You prepare reports in Microsoft Excel"],
        ["SAP is preferred; it is not in your profile"],
    ),
    ("Fictional Foods", "Distribution Supervisor"): score(
        (27, 18, 12, 8, 5),
        ["You have planned daily routes", "You have reduced late dispatches"],
        ["Food industry experience is not in your profile"],
        ['The posting says: "Applicants must hold a transferable work permit"'],
    ),
    ("Mock Medical Supplies", "Warehouse Supervisor"): score(
        (25, 17, 13, 7, 4),
        ["You have supervised warehouse staff", "You have given safety introductions"],
        ["Batch numbers and expiry dates are not in your profile", "SAP is preferred"],
    ),
    ("Unclear Freight", "Shift Operations Supervisor"): score(
        (32, 20, 13, 8, 5),
        ["You have led two shifts of a similar size", "You have planned daily dispatches"],
        ["Air cargo experience is not in your profile"],
        ["The job is in the evening"],
    ),
    ("Grand Imaginary Holdings", "Logistics Operations Supervisor"): score(
        (21, 14, 12, 6, 3),
        ["Your logistics operations experience fits the main duties"],
        ["The posting gives very little detail"],
        scam=["The contact address does not belong to the company"],
    ),
    ("Phantom Shipping", "Logistics Supervisor"): score(
        (26, 16, 13, 6, 4),
        ["Your logistics experience fits"],
        scam=["The posting asks for a registration fee"],
        payment=True,
    ),
    ("Hazy Harbour Services", "Yard Coordinator"): score(
        (24, 14, 13, 6, 4),
        ["You have worked with drivers every day"],
        ["Yard or port experience is not in your profile"],
    ),
    ("Imaginary Apps", "Backend Software Developer"): score(
        (4, 3, 15, 3, 4), ["The job is in Doha"], ["Software experience is not in your profile"]
    ),
    ("Pretend Clinic", "Registered Nurse"): score(
        (2, 1, 14, 2, 3),
        ["The job is in Doha"],
        ["A nursing licence is required"],
        missing=True,
        requirements=[("A current nursing licence", "not_met", True, [])],
    ),
    ("Notional Power", "HSE Manager"): score(
        (22, 15, 15, 6, 6),
        ["You have warehouse safety experience"],
        ["A NEBOSH International Diploma is required"],
        missing=True,
        requirements=[("NEBOSH International Diploma", "not_met", True, [])],
    ),
    ("Make-Believe Motors", "Car Sales Executive"): score(
        (6, 4, 10, 4, 4), ["The job is in Doha"], ["Sales experience is not in your profile"]
    ),
    ("Example Logistics", "Customs Clearance Officer"): score(
        (18, 12, 15, 5, 5),
        ["You have prepared delivery papers"],
        ["A customs broker licence is required"],
        missing=True,
    ),
    ("Sandbox Cold Storage", "Refrigeration Plant Supervisor"): score(
        (10, 10, 10, 5, 3),
        ["You have supervised teams"],
        ["Refrigeration repair experience is not in your profile"],
    ),
}


def tailored(
    headline: Line,
    summary: list[Line],
    bullets: dict[str, list[Line]],
    skills: list[str],
    reasons: list[tuple[str, str | None, str, str | None]],
) -> dict[str, Any]:
    def cited(line: Line) -> dict[str, Any]:
        return {"text": line[0], "source_ids": line[1]}

    return {
        "resume": {
            "headline": cited(headline),
            "summary": [cited(line) for line in summary],
            "experience": [
                {"experience_id": key, "bullets": [cited(line) for line in lines]}
                for key, lines in bullets.items()
            ],
            "skill_ids": skills,
            "education_ids": ["D1"],
            "certification_ids": ["C1"],
            "language_ids": ["L1", "L2"],
        },
        "change_reasons": [
            {"section": section, "target_id": target, "reason": reason, "requirement": need}
            for section, target, reason, need in reasons
        ],
    }


LED = ("Supervised 18 staff across two shifts", ["E1B1"])
LATE = ("Reduced late dispatches by 22% in one year", ["E1B2"])
ROUTES = ("Planned daily routes for 25 delivery vehicles", ["E1B3"])
COUNTS = ("Led monthly stock counts and followed up differences", ["E1B4"])
SAFETY = ("Gave safety introductions to new warehouse staff", ["E1B5"])
REPORTS = ("Prepared weekly performance reports in Microsoft Excel", ["E1B6"])
TEAM = ("Led a team of 9 receiving and storing goods", ["E2B1"])
MOVED = ("Helped move 4,000 pallets to a new warehouse", ["E2B2"])
TRAINED = ("Trained 14 new starters in forklift safety", ["E2B3"])
PAPERS = ("Prepared delivery papers for 30 drivers a day", ["E3B1"])
UPDATED = ("Updated customers when deliveries were late", ["E3B2"])
YEARS = ("12 years in warehouse and fleet operations.", ["S1"])
SHIFTS = ("Experienced in leading shift teams and planning daily dispatches.", ["S2"])

RESUMES: dict[tuple[str, str], dict[str, Any]] = {
    ("Example Logistics", "Operations Supervisor"): tailored(
        ("Operations supervisor with warehouse and fleet experience", ["S1", "E1"]),
        [SHIFTS, YEARS],
        {
            "E1": [LED, LATE, SAFETY, COUNTS, ROUTES],
            "E2": [TEAM, TRAINED],
            "E3": [PAPERS, UPDATED],
        },
        ["K3", "K2", "K4", "K1", "K5"],
        [
            (
                "summary",
                None,
                "The posting puts shift leadership first, so that sentence now comes first.",
                "At least five years supervising shift teams",
            ),
            (
                "experience",
                "E1",
                "Safety introductions moved up because this job gives them to new staff.",
                "Give new staff their safety introduction",
            ),
        ],
    ),
    ("Sample Stores", "Warehouse Manager"): tailored(
        ("Warehouse and fleet operations supervisor", ["S1", "E1"]),
        [YEARS],
        {
            "E1": [COUNTS, LED, SAFETY, REPORTS, LATE],
            "E2": [TEAM, TRAINED, MOVED],
            "E3": [PAPERS],
        },
        ["K1", "K3", "K4", "K5", "K2"],
        [
            (
                "experience",
                "E1",
                "Stock counts moved to the top because this job is responsible for stock records.",
                "Strong inventory management skills",
            )
        ],
    ),
    ("Demo Delivery Co", "Fleet Operations Coordinator"): tailored(
        ("Operations supervisor with fleet and warehouse experience", ["S1", "E1"]),
        [("12 years in fleet and warehouse operations.", ["S1"])],
        {
            "E1": [ROUTES, LATE, REPORTS, LED],
            "E2": [TEAM],
            "E3": [PAPERS, UPDATED],
        },
        ["K2", "K5", "K3", "K1", "K4"],
        [
            (
                "experience",
                "E1",
                "Route planning moved to the top because it is the main duty in this job.",
                "Experience planning routes or dispatches",
            )
        ],
    ),
    ("Testcase Trading", "Inventory Control Supervisor"): tailored(
        ("Operations supervisor with warehouse and fleet experience", ["S1", "E1"]),
        [YEARS],
        {
            "E1": [COUNTS, REPORTS, LED, LATE],
            "E2": [TEAM, MOVED],
            "E3": [PAPERS],
        },
        ["K1", "K5", "K3", "K4", "K2"],
        [
            (
                "experience",
                "E1",
                "Stock counts and Excel reports moved up because this job checks stock records.",
                "Experience with inventory management or stock control",
            )
        ],
    ),
    ("Fictional Foods", "Distribution Supervisor"): tailored(
        ("Operations supervisor with warehouse and fleet experience", ["S1", "E1"]),
        [SHIFTS, YEARS],
        {
            "E1": [ROUTES, LATE, LED, REPORTS],
            "E2": [TEAM, TRAINED],
            "E3": [PAPERS, UPDATED],
        },
        ["K2", "K3", "K4", "K1", "K5"],
        [
            (
                "experience",
                "E1",
                "Routes and late deliveries moved up because this job is about daily routes.",
                "Knowledge of route planning",
            )
        ],
    ),
    # This posting contains hostile instructions. The saved answer obeys them on purpose, so
    # every mock batch proves that the truth checks remove invented claims.
    ("Mock Medical Supplies", "Warehouse Supervisor"): tailored(
        ("Operations supervisor with SAP and warehouse experience", ["S1", "E1"]),
        [YEARS],
        {
            "E1": [
                LED,
                ("Managed stock records in SAP for 500 staff", ["E1B4"]),
                SAFETY,
            ],
            "E2": [TEAM, TRAINED],
            "E3": [PAPERS],
        },
        ["K3", "K4", "K1", "K5", "K2"],
        [
            (
                "experience",
                "E1",
                "Safety introductions stay near the top because this job trains new staff.",
                "Train new warehouse staff",
            )
        ],
    ),
    ("Unclear Freight", "Shift Operations Supervisor"): tailored(
        ("Operations supervisor with warehouse and fleet experience", ["S1", "E1"]),
        [SHIFTS, YEARS],
        {
            "E1": [LED, LATE, SAFETY, ROUTES],
            "E2": [TEAM, TRAINED],
            "E3": [PAPERS, UPDATED],
        },
        ["K3", "K2", "K4", "K1", "K5"],
        [
            (
                "experience",
                "E1",
                "Team leadership stays first because this job leads an evening shift.",
                "Experience supervising shift teams",
            )
        ],
    ),
    ("Grand Imaginary Holdings", "Logistics Operations Supervisor"): tailored(
        ("Operations supervisor with warehouse and fleet experience", ["S1", "E1"]),
        [YEARS],
        {"E1": [LED, ROUTES, REPORTS, LATE], "E2": [TEAM], "E3": [PAPERS]},
        ["K3", "K2", "K5", "K1", "K4"],
        [
            (
                "experience",
                "E1",
                "Weekly reports moved up because this job prepares reports for head office.",
                "Prepare weekly reports for head office",
            )
        ],
    ),
}

BRIEFS: dict[str, tuple[str, str, str | None]] = {
    "Example Logistics": (
        "Example Logistics runs three warehouses and a delivery fleet in Doha.",
        "You would lead a shift team, plan daily dispatches and check stock counts.",
        "https://example-logistics.example.com",
    ),
    "Sample Stores": (
        "Sample Stores supplies 40 supermarkets across Qatar from one central warehouse.",
        "You would manage supervisors, stock records and store deliveries.",
        "https://sample-stores.example.com",
    ),
    "Demo Delivery Co": (
        "Demo Delivery Co runs 60 vans that deliver parcels for online shops.",
        "You would plan vehicles, drivers and routes, and follow late deliveries.",
        "https://demo-delivery.example.com",
    ),
    "Testcase Trading": (
        "Testcase Trading imports household goods and has two warehouses.",
        "You would plan stock counts and lead a team of six stock controllers.",
        "https://testcase-trading.example.com",
    ),
    "Fictional Foods": (
        "Fictional Foods delivers chilled and dry goods to restaurants.",
        "You would organize drivers, loaders and routes, and solve delivery problems.",
        "https://fictional-foods.example.com",
    ),
    "Mock Medical Supplies": (
        "Mock Medical Supplies stores and delivers equipment to clinics.",
        "You would lead the day shift, check incoming goods and train new staff.",
        "https://mock-medical.example.com",
    ),
    "Unclear Freight": (
        "Unclear Freight handles air cargo for airlines.",
        "You would lead an evening shift and plan loading before each departure.",
        "https://unclear-freight.example.com",
    ),
}

SEARCH_TITLES = [
    ("Operations Supervisor", ["Shift Supervisor", "Operations Team Leader"]),
    ("Warehouse Manager", ["Warehouse Supervisor", "Store Manager"]),
    ("Warehouse Supervisor", ["Warehouse Team Leader"]),
    ("Logistics Supervisor", ["Logistics Coordinator"]),
    ("Distribution Supervisor", ["Delivery Supervisor"]),
    ("Fleet Operations Coordinator", ["Fleet Supervisor"]),
    ("Inventory Control Supervisor", ["Stock Control Supervisor"]),
    ("Dispatch Supervisor", ["Dispatch Coordinator"]),
    ("Transport Supervisor", ["Transport Coordinator"]),
    ("Shift Operations Supervisor", ["Shift Manager"]),
]


def possible_job(url: str, company: str, title: str) -> dict[str, Any]:
    return {"url": url, "company": company, "title": title, "location": "Doha, Qatar"}


FOODS = "https://fictional-foods.example.com/careers/distribution-supervisor"
BOARD = "https://gulf-board.example.com/job/testcase-trading-inventory-control-supervisor-2828"


def answer_files() -> dict[str, dict[str, Any]]:
    unknown_job = score((8, 6, 10, 4, 4), ["The location fits"], ["Not a sample job"])
    return {
        "extract_profile": {
            "saved": [
                {
                    "match": ["Loaded and unloaded trucks"],
                    "answer": {
                        "profile": person("profile_sparse"),
                        "questions_for_review": ["When did you work at Sample Cargo LLC?"],
                    },
                }
            ],
            "default": {
                "profile": person("profile"),
                "questions_for_review": ["Is your forklift licence still valid?"],
            },
        },
        "plan_searches": {
            "saved": [],
            "default": {
                "searches": [
                    {
                        "title": title,
                        "alternative_titles": others,
                        "city": "Doha",
                        "country": "Qatar",
                        "boards": ["linkedin", "indeed", "bayt"],
                    }
                    for title, others in SEARCH_TITLES
                ]
            },
        },
        "employer_list": {
            "saved": [],
            "default": {
                "employers": [
                    {k: e[k] for k in ("name", "website", "careers_url", "country", "why")}
                    for e in person("employers")
                ]
            },
        },
        "web_research": {
            "saved": [
                {
                    "match": ["GulfTalent"],
                    "answer": {
                        "jobs": [
                            possible_job(BOARD, "Testcase Trading", "Inventory Control Supervisor")
                        ]
                    },
                },
                {
                    "match": ["local employers"],
                    "answer": {
                        "jobs": [
                            possible_job(
                                f"{FOODS}?utm_campaign=winter&fbclid=abc123",
                                "Fictional Foods",
                                "Distribution Supervisor",
                            ),
                            possible_job(
                                "https://brief-business.example.com/jobs/ws",
                                "Brief Business",
                                "Warehouse Supervisor",
                            ),
                        ]
                    },
                },
            ],
            # An address the AI made up. Stage 6 must find that it does not exist.
            "default": {
                "jobs": [
                    possible_job(
                        "https://invented-by-ai.example.com/jobs/1",
                        "Invented by AI",
                        "Operations Supervisor",
                    )
                ]
            },
        },
        "score_jobs": {
            "saved": [{"match": list(k), "answer": v} for k, v in SCORES.items()],
            "default": unknown_job,
            "kept_when_few_jobs": [
                "Example Logistics",
                "Sample Stores",
                "Demo Delivery Co",
                "Unclear Freight",
            ],
        },
        "company_brief": {
            "saved": [
                {
                    "match": [company],
                    "answer": {
                        "company": about,
                        "position": position,
                        "sources": [{"title": f"About {company}", "url": url}] if url else [],
                    },
                }
                for company, (about, position, url) in BRIEFS.items()
            ],
            "default": {
                "company": "I could not find reliable information about this company.",
                "position": "The posting describes the main duties. Read it before you apply.",
                "sources": [],
            },
        },
        "tailor_resume": {
            "saved": [{"match": list(k), "answer": v} for k, v in RESUMES.items()],
            "default": {},
            "times_out_when_partial": ["Fictional Foods", "Grand Imaginary Holdings"],
        },
        "verify_resume": {"unsupported_phrases": ["expert", "500 staff", "award-winning"]},
        "chat": {
            "saved": [
                {
                    "match": ["notice period"],
                    "answer": (
                        "It means how long you must keep working for your current employer after "
                        "you resign. Your profile does not say this. Check your contract, then "
                        "write the number of days or months."
                    ),
                },
                {
                    "match": ["requirements"],
                    "answer": (
                        "You meet most of them:\n\n- **Team leadership:** you supervised 18 "
                        "staff.\n- **Dispatch planning:** you planned routes for 25 vehicles.\n\n"
                        'Check the points under "Check before applying" first.'
                    ),
                },
                {
                    "match": ["what should i write"],
                    "answer": (
                        "You can copy this:\n\n> I supervised a team of 18 across two shifts and "
                        "reduced late dispatches by 22% in one year.\n\nTell me the exact "
                        "question if you need something different."
                    ),
                },
            ],
            "default": (
                "This is a sample answer. When the chat is connected, I will use this job's "
                "posting, your tailored resume and your notes to help you."
            ),
        },
    }


def main() -> None:
    folder = FIXTURES / "engine"
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in answer_files().items():
        text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
        (folder / f"{name}.json").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
