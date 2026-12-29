"""Unit tests for the deterministic bullet quality rubric."""

from core.utils.bullet_quality import audit_bullet, audit_entry, audit_sections


def test_clean_xyz_bullet_scores_100() -> None:
    bullet = (
        "Architected an async FastAPI ingestion pipeline with Redis queues, "
        "cutting document processing latency by 42% across 15,000 daily uploads."
    )
    result = audit_bullet(bullet)
    assert 14 <= result["word_count"] <= 28
    assert result["score"] == 100
    assert result["issues"] == []


def test_length_and_multi_sentence_rules() -> None:
    short = audit_bullet("Built a FastAPI service.")
    short_kinds = {i["kind"] for i in short["issues"]}
    assert "too_short" in short_kinds
    assert short["score"] < 80

    long_text = (
        "Designed and implemented a distributed microservices architecture using FastAPI, "
        "PostgreSQL, Redis, Docker, and Kubernetes across multiple cloud regions while "
        "coordinating automated deployment pipelines, observability dashboards, alerting "
        "rules, and zero-downtime schema migrations for twenty engineers."
    )
    long_res = audit_bullet(long_text)
    assert long_res["word_count"] > 32
    assert "too_long" in {i["kind"] for i in long_res["issues"]}

    multi = audit_bullet(
        "Built a Python ETL pipeline with Airflow. Reduced batch runtime by 35% for analytics teams."
    )
    assert "multi_sentence" in {i["kind"] for i in multi["issues"]}

    # Abbreviations / tech names with dots must NOT trigger multi_sentence
    tech_dots = audit_bullet(
        "Built a Node.js and Next.js v2.0 dashboard with PostgreSQL, serving 12,000 weekly active users reliably."
    )
    assert "multi_sentence" not in {i["kind"] for i in tech_dots["issues"]}


def test_weak_verbs_and_first_person_openers() -> None:
    weak_samples = [
        "Utilized Python and FastAPI to build an internal reporting API for 200 analysts.",
        "Employed Docker containers to package microservices for staging and production deployments.",
        "Leveraged Redis caching to reduce PostgreSQL read latency by 30% during peak traffic.",
        "Responsible for maintaining CI/CD pipelines in GitHub Actions across 12 repositories.",
        "Worked on React components for the billing dashboard used by 5,000 enterprise accounts.",
        "Helped migrate legacy SQL queries to PostgreSQL with 25% faster p95 response times.",
        "Assisted engineers with Kubernetes cluster upgrades and Prometheus alerting rules.",
        "I engineered a TypeScript CLI tool that automated 40 weekly release checks.",
    ]
    for sample in weak_samples:
        res = audit_bullet(sample)
        assert "weak_verb" in {i["kind"] for i in res["issues"]}, sample


def test_fluff_and_cliche_detector() -> None:
    samples = [
        "Built a seamless React checkout flow for 10,000 monthly customers.",
        "Engineered a robust FastAPI backend with PostgreSQL for optimal performance.",
        "Created a cutting-edge PyTorch classifier for scalability and maintainability.",
        "Designed a user-friendly TypeScript portal streamlining workflows across 4 teams.",
    ]
    for sample in samples:
        res = audit_bullet(sample)
        assert "fluff" in {i["kind"] for i in res["issues"]}, sample


def test_specificity_detector() -> None:
    vague = audit_bullet(
        "Designed an internal reporting feature that improved team visibility and simplified daily review tasks."
    )
    assert "low_specificity" in {i["kind"] for i in vague["issues"]}

    with_metric = audit_bullet(
        "Designed an internal reporting feature that reduced weekly manual review time by 45% across teams."
    )
    assert "low_specificity" not in {i["kind"] for i in with_metric["issues"]}

    with_tool = audit_bullet(
        "Designed an internal PostgreSQL reporting view that simplified daily release readiness reviews."
    )
    assert "low_specificity" not in {i["kind"] for i in with_tool["issues"]}


def test_formatting_and_broken_grammar() -> None:
    bad = audit_bullet(
        "- built a AI/ML pipeline and with Python to process the the logs"
    )
    kinds = {i["kind"] for i in bad["issues"]}
    assert "formatting" in kinds
    assert "broken_grammar" in kinds

    # Ensure valid "a unified" / "a user" do NOT trigger broken_grammar
    good = audit_bullet(
        "Built a unified FastAPI gateway and a user onboarding service handling 8,000 daily requests."
    )
    assert "broken_grammar" not in {i["kind"] for i in good["issues"]}


def test_entry_duplicates_and_bullet_count_advisories() -> None:
    clean_bullet = (
        "Architected an async FastAPI ingestion pipeline with Redis queues, "
        "cutting document processing latency by 42% across 15,000 daily uploads."
    )
    entry_dup = audit_entry(
        {
            "title": "YARBA",
            "bullets": [
                clean_bullet,
                clean_bullet,
            ],
        },
        section_title="Projects",
        layout="bullets",
    )
    assert "duplicate" in {i["kind"] for i in entry_dup["bullets"][1]["issues"]}
    assert entry_dup["bullets"][0]["score"] == 100
    assert entry_dup["bullets"][1]["score"] < 100

    # >5 bullets for Projects triggers entry_bullet_count
    project_bullets = [
        f"Built module {i} in Python with FastAPI and Redis, cutting p95 latency by {10 + i}% across services."
        for i in range(6)
    ]
    proj_audit = audit_entry(
        {"title": "Big Project", "bullets": project_bullets},
        section_title="Projects",
        layout="bullets",
    )
    assert "entry_bullet_count" in {i["kind"] for i in proj_audit["issues"]}

    # >12 bullets for Work Experience triggers entry_bullet_count, <=12 does not
    role_bullets_12 = [
        f"Engineered service {i} in Go and PostgreSQL, processing {1000 + i * 100} events per second reliably."
        for i in range(12)
    ]
    role_ok = audit_entry(
        {"title": "Senior Engineer", "bullets": role_bullets_12},
        section_title="Work Experience",
        layout="timeline",
    )
    assert "entry_bullet_count" not in {i["kind"] for i in role_ok["issues"]}

    role_13 = audit_entry(
        {
            "title": "Senior Engineer",
            "bullets": role_bullets_12
            + [
                "Automated Kubernetes canary rollouts in GitHub Actions, cutting deployment failures by 60%."
            ],
        },
        section_title="Work Experience",
        layout="timeline",
    )
    assert "entry_bullet_count" in {i["kind"] for i in role_13["issues"]}


def test_audit_sections_aggregates_scores_and_counts() -> None:
    report = audit_sections(
        [
            {
                "id": "sec-1",
                "title": "Projects",
                "layout": "bullets",
                "entries": [
                    {
                        "title": "Alpha",
                        "source_key": "github:alice/alpha",
                        "bullets": [
                            "Architected an async FastAPI ingestion pipeline with Redis queues, cutting latency by 42% across 15,000 daily uploads.",
                            "Utilized a AI/ML script.",
                        ],
                    }
                ],
            }
        ]
    )
    assert 0 <= report["overall_score"] <= 100
    assert report["total_bullets"] == 2
    assert report["total_issues"] >= 3
    assert report["issue_counts"]["weak_verb"] == 1
    assert report["issue_counts"]["too_short"] == 1
    assert report["issue_counts"]["broken_grammar"] == 1
    assert report["sections"][0]["entries"][0]["source_key"] == "github:alice/alpha"


def test_audit_flags_empty_body_and_unmatched_quotes() -> None:
    empty_pub = audit_entry(
        {
            "title": "Egg Shape Index Paper",
            "subtitle": "Nature Scientific Reports",
            "description": "",
            "bullets": [],
        },
        section_title="Publications",
        layout="bullets",
    )
    assert "empty_body" in {i["kind"] for i in empty_pub["issues"]}
    assert empty_pub["score"] < 100

    unmatched_award = audit_entry(
        {
            "title": "TUBITAK Winner",
            "description": 'Egg Sex Classification" won first prize in 2019.',
            "bullets": [],
        },
        section_title="Awards",
        layout="bullets",
    )
    assert "formatting" in {i["kind"] for i in unmatched_award["issues"]}
    assert unmatched_award["score"] < 100

    unmatched_bullet = audit_bullet(
        'Built an async FastAPI pipeline for "real-time ingestion across 12,000 daily uploads.'
    )
    assert "formatting" in {i["kind"] for i in unmatched_bullet["issues"]}
