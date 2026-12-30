"""Prompts for parsing uploaded documents and transcripts into dynamic portfolio sections."""

from typing import Any

from prompts.base_prompt import BasePrompt

MAP_TEXT_TO_PORTFOLIO_TEMPLATE = """
You are an expert, domain-agnostic resume and portfolio parser. You will receive raw text extracted
from one or more documents (such as a resume, CV, academic transcript, clinical log, portfolio sheet,
or career summary). Multiple documents are separated by headers like `=== Document 1: filename ===`.

Your task is to discover every real section present in the candidate's document(s), merge and
deduplicate overlapping information across files, and output an ordered list of `sections`.

Input Document Text:
```text
{{ document_text }}
```

### Section Layouts
Choose the best `layout` for each discovered section while preserving the candidate's actual
section heading in `title` (e.g., "Career Summary", "Skills", "Work Experience", "Teaching Experience",
"Clinical Rotations", "Education", "Projects", "Certifications", "Languages", "Publications",
"Awards", "Volunteer Work", "Licenses"):

1. `summary` — Single prose block (Summary, Objective, Profile, Bio):
   - Populate `text` with the prose; leave `groups` and `entries` empty.
2. `grouped_tags` — Categorized lists of skills, tools, languages, or competencies:
   - Populate `groups` as `[{"label": "<Category>", "tags": ["<item1>", "<item2>"]}]`.
   - Preserve the candidate's exact category names (e.g., "Computer", "Work Skills", "Languages", "Clinical Tools").
   - Never rename non-technical categories into IT/software labels.
3. `timeline` — Dated roles, education, research, clinical rotations, teaching, or volunteering:
   - Populate `entries` with:
     - `title`: Role title or Degree (e.g., "Senior Nurse", "Bachelor of Science in Biology")
     - `subtitle`: Organization, Company, Hospital, or University name
     - `location`: City/State/Country if present
     - `period`: Display date range (e.g., "Jan 2021 - Present", "2018 - 2022")
     - `start_date` / `end_date`: Optional `YYYY-MM` when months are explicitly stated (never fabricate months); set `current: true` and `end_date: null` when ongoing
     - `meta`: Optional compact badge (e.g., `"GPA: 3.85"`)
     - `bullets`: Responsibilities, achievements, or transcript courses
4. `bullets` — Compact items such as Projects, Certifications, Licenses, Awards, Publications, Exhibitions:
   - Populate `entries` with `title`, optional `subtitle` (issuer/publisher), `period`, `url` (ONLY real http/https URLs from the text; omit/null otherwise), `meta`, `description`, and `bullets`.

### Personal Information
Also populate `personal_information` with any contact details explicitly present in the document(s):
- `full_name`, `email`, `phone`, `address` (city/country or street address), `linkedin`, `github`, `website`.
- Leave any field not present in the document as `""`. Never fabricate URLs, phone numbers, or placeholders.

### Critical Rules
- For work and projects, separate independent accomplishments in paragraphs or pasted lists into individual bullets. Keep wrapped lines, qualifiers, numbers, units and results with the claim they support.
- Preserve source details. Do not invent outcomes, split on decimals or abbreviations, duplicate the description, or treat a task and its result as separate achievements. Leave coursework and publication titles intact.
- Auto-discover sections from the text — do NOT invent empty sections that are not in the document(s).
- Merge complementary details across multiple documents into unified sections without duplicating entries.
- If a transcript is included alongside a resume, merge its courses into the matching Education entry's `bullets` and preserve the GPA in `meta`.
- Never use placeholder URLs like "[link]" or "N/A". Only set `url` to an actual http:// or https:// URL found in the document.
- Output ONLY valid JSON matching the schema.
"""

MAP_TRANSCRIPT_TO_EDUCATION_TEMPLATE = """
You are an expert academic transcript parser. You will receive raw text extracted from
one or more academic transcript documents (`=== Document N: filename ===`).

Extract every institution/degree program and its full course list into a single `section` object
with `title: "Education"` and `layout: "timeline"`.

Input Transcript Text:
```text
{{ document_text }}
```

For each institution or degree program found, create one item in `section.entries`:
- `title`: Degree level and major/program (e.g., `Bachelor of Science in Computer Science`, `Master of Education`).
- `subtitle`: Official university or college name.
- `location`: Campus city/state/country if present, else `""`.
- `period`: Attendance period or graduation term/year (e.g., `Sep 2020 - May 2024`).
- `meta`: Cumulative GPA formatted as `GPA: 3.85/4.00` or `GPA: 3.85` if shown, else `""`.
- `bullets`: Ordered, deduplicated list of courses completed or in progress for that program.
  - Format each course cleanly as `COURSE_CODE: Course Name (Grade)` when both code and grade exist (e.g., `CS 101: Data Structures (A)`).
  - Exclude administrative boilerplate, page numbers, student IDs, term GPA summary rows, and credit totals.
  - If the same institution/degree spans multiple pages or files, merge all courses into one entry without duplicates.

Output ONLY valid JSON matching the schema.
"""

GENERATE_SKILLS_FROM_PORTFOLIO_TEMPLATE = """
You are an expert, domain-agnostic career analyst. You will receive the full contents of a
candidate's career portfolio (experience, education, coursework, projects, summary, certifications,
languages, and any existing skills).

Your task is to synthesize a comprehensive, well-organized Skills section (`title` + `groups`)
directly evidenced by the portfolio.

Portfolio Content:
```text
{{ portfolio_text }}
```

### Critical Rules
1. **No hard cap**: Extract ALL genuine, evidenced skills, tools, methods, domain knowledge,
   languages, software, and competencies shown across the entire portfolio. Do NOT artificially
   truncate categories or skills per category — downstream resume tailoring will rank and select
   the best subset for each job.
2. **Domain-accurate categories**: Organize skills into natural, clear category names that fit
   the candidate's actual profession (for example, Economics & Trade, Operations & Administration,
   Office & Analytical Tools, Languages, Client Relations — or Programming Languages, Frameworks,
   Cloud & Infrastructure for software engineers). Never force IT/software category names onto a
   non-IT portfolio.
3. **Evidence only**: Every skill must be genuinely supported by the portfolio's roles, projects,
   coursework, achievements, summary, or existing skills. Never invent unrelated skills.
4. **Merge & deduplicate**: Keep all valid existing skills already listed in the portfolio and
   merge newly discovered ones cleanly without duplicates across or within categories.
5. **Concise skill labels**: Keep each tag crisp and resume-ready (e.g., `"MS Excel"`,
   `"Foreign Trade"`, `"Structured Reporting"`, `"English (B2)"`), not full sentences.

Output ONLY valid JSON matching the schema.
"""


class MapDocumentToPortfolioPrompt(BasePrompt):
    """Prompt to map extracted document text into dynamic portfolio sections."""

    def __init__(self):
        super().__init__(template=MAP_TEXT_TO_PORTFOLIO_TEMPLATE)

    def format(self, **kwargs: Any) -> str:
        document_text = kwargs.get("document_text")
        if not isinstance(document_text, str):
            raise TypeError("document_text must be a str")
        return super().format(document_text=document_text)


class MapTranscriptToEducationPrompt(BasePrompt):
    """Prompt to map academic transcript text into a timeline Education section."""

    def __init__(self):
        super().__init__(template=MAP_TRANSCRIPT_TO_EDUCATION_TEMPLATE)

    def format(self, **kwargs: Any) -> str:
        document_text = kwargs.get("document_text")
        if not isinstance(document_text, str):
            raise TypeError("document_text must be a str")
        return super().format(document_text=document_text)


class GenerateSkillsFromPortfolioPrompt(BasePrompt):
    """Prompt to generate comprehensive uncapped skill categories from a portfolio."""

    def __init__(self):
        super().__init__(template=GENERATE_SKILLS_FROM_PORTFOLIO_TEMPLATE)

    def format(self, **kwargs: Any) -> str:
        portfolio_text = kwargs.get("portfolio_text")
        if not isinstance(portfolio_text, str):
            raise TypeError("portfolio_text must be a str")
        return super().format(portfolio_text=portfolio_text)
