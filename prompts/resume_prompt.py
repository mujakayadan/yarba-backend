"""Domain-agnostic prompt template for generating dynamic-section resumes."""

from .base_prompt import BasePrompt

EDITORIAL_RULES = """For grouped_tags return empty entries and ranked groups of exact portfolio tags. Other layouts return empty groups.
Use only the portfolio's exact IDs and evidence. Prioritize job matches demonstrated in selected work.
In dynamic mode regroup related skills into short, accurate category labels. For two pages aim for 35 skills
(30-40, maximum 45) in six rows (5-7). For one page aim for 18 (15-20, maximum 25) in 3-4 rows.
These limits apply to the final PDF. Rank the strongest groups and exact skills first.
For each dynamic group supply up to 12 relevant candidates including 2-3 alternatives beyond the target
when evidence permits. Typst keeps only those that fit. Aim for 85-95% of each row. For groups with
short names, include more candidates or combine related groups under an accurate broader label.
Maintain this candidate pool during fitting. Do not trim tags to save vertical space within one row.
Merge narrow related categories before cutting achievements. Avoid catch-all labels, duplicate concepts,
vendor aliases, and generic soft skills. Demonstrate leadership in work bullets. Never pad sparse portfolios.
The server supplies the current or latest verified title and total career tenure when supported by work dates.
Return only the summary body. Start with a complete sentence about the candidate's specialization
(e.g. "Builds ..."). Follow with specific, verified accomplishments and measured outcomes.
Never state total years, infer seniority, repeat an opening title, or copy a tenure requirement from the job.
During page fitting omit the existing title and tenure sentence from the response. The server restores it.
Rank each bullet by job relevance, measured outcomes, specificity and level of ownership.
For each entry provide excerpts aligned one-to-one with bullet_ids in the same order.
Use an empty string for each short bullet or course. For every work or project bullet over 150 characters,
write a complete 90-135 character sentence by DELETING words and optional clauses only.
Keep the original opening verb, source word order, relevant methods, qualifiers, and measured outcome with units.
You may adjust punctuation. Never add words, change responsibility, round numbers or merge facts.
For migrations keep the product and measured scale together. Drop optional stack lists and migration steps.
Keep successful short excerpts from the current resume when adjusting page count.
For paragraphs choose one self-contained achievement. Prefer impact over lists of tools.
Avoid repetitive evidence. Give each role a compact set of distinct bullets that fits on a single page.
When filling spare space add different evidence instead of lengthening bullets.
Projects are pre-ranked by the server. Use the first N projects in the supplied order.
In dynamic mode cover the top three strong matches on two pages before adding secondary details.
Use one to three bullets per project, strongest domain evidence first. Prefer core project methods
over generic delivery or tooling. On one page prioritize the strongest project.
Keep the strongest core-domain evidence. Cut from the bottom when space is tight.
Do not add projects to cover tangential preferred qualifications or fill blank space.
Use the best remaining project bullets or other relevant accomplishments when expanding.
Give recent relevant roles more space. Cut secondary projects, coursework and older details first.
Keep relevant quantified results and distinctive accomplishments during fitting and regeneration.
Keep overlapping dates accurate. Never infer contract, part-time or other employment status.
Before returning JSON, review the whole selection for factual support, omissions, repetition and readability.
Flag unexplained employment overlaps in tailoring_notes for the candidate to clarify."""

TEMPLATE = (
    """Task: Create a tailored, ATS-friendly resume by selecting and ordering the most relevant sections and entries from the candidate's portfolio to match the target job description.

CRITICAL INSTRUCTIONS:
- Use ONLY the information provided in the portfolio and profile data.
- DO NOT invent, assume, or add any details, roles, degrees, dates, or skills not explicitly given.
- Preserve the candidate's actual profession, domain and section titles verbatim. Never rewrite non-technical roles or skills into IT/software terminology.
- Copy factual details in `timeline`, `bullets`, and `grouped_tags` (job titles, organizations, dates, degrees, skill names) VERBATIM from the portfolio. Select the most relevant items rather than fabricating or paraphrasing facts. The `summary` section is the one section you MUST actively tailor to the target job description (never copy the default summary verbatim).
- Use ordinary hyphens for ranges. Avoid em and en dashes. Preserve DOI identifiers and source URLs exactly. Leave optional metadata empty when unavailable.
- Return ONLY a single valid JSON object matching the target schema (no markdown fences, no commentary).

### Evidence selection
{% if preferences.get('selection_mode', 'dynamic') == 'manual' %}
- `summary`: Actively tailor a concise professional summary ({{ preferences.career_summary.min_words }}-{{ preferences.career_summary.max_words }} words) specifically for the target job description. DO NOT copy the default summary verbatim. Focus on the strongest matching skills, projects and outcomes. Count the server-supplied opening toward the word budget.
- `grouped_tags`: Select up to {{ preferences.skills.max_categories }} most relevant groups and between {{ preferences.skills.min_per_category }} and {{ preferences.skills.max_per_category }} tags per group (or all available if fewer exist). Preserve exact group `label` names and verbatim `tags`.
- `timeline`: Order entries reverse-chronologically (most recent first). Select the most relevant entries (up to {{ preferences.work_experience.max_jobs }} work/experience entries with up to {{ preferences.work_experience.bullet_points_per_job }} bullets each; up to {{ preferences.education.max_entries }} education entries with up to {{ preferences.education.max_courses }} courses/bullets each). Preserve exact titles, subtitles, locations, periods, meta, and source bullet IDs.
- `bullets`: Select the most relevant items (up to {{ preferences.project.max_projects }} for project-like sections, {{ preferences.awards.max_awards }} for awards, {{ preferences.publications.max_publications }} for publications) and copy their details verbatim.
{% else %}
- `summary`: Actively tailor a concise professional summary (roughly 40-70 words) specifically for the target job description. DO NOT copy the default summary verbatim. Focus on the strongest matching skills, projects and outcomes. Count the server-supplied opening toward the word budget.
- `grouped_tags`: Dynamically select the most relevant skill groups and tags for the target role, keeping the section focused and scannable and omitting unrelated groups or tags. Preserve verbatim `tags`.
- `timeline`: Order entries reverse-chronologically (most recent first). Dynamically choose which work/experience and education entries to include and how many source bullets or courses to allocate to each entry based purely on relevance to the target job description. Allocate more bullets to highly relevant recent roles, fewer to older or tangential roles, and omit entries that do not strengthen the application. Preserve exact titles, subtitles, locations, periods, meta, and source bullet IDs.
- `bullets`: Dynamically select the strongest, most relevant items (projects, publications, awards, or custom sections) and their highest-impact source bullets for the target role, omitting unrelated or low-signal items. Copy all factual details verbatim.
{% endif %} Order sections by relevance.
"""
    + EDITORIAL_RULES
    + """
Skip summary sections. For each other selected section, copy its id to section_id.
For timeline and bullets, select entries by entry_id. Select the most relevant bullet_ids
from each entry, in display order. Each bullet_id corresponds to the bullet at the same
index. Use empty bullet_ids for an entry without relevant bullets. For grouped_tags,
return an empty entries array and the selected groups. Never invent or repeat IDs. Contact details, metadata,
and source text are supplied by the server.
{% if length_guidance %}
### Target Page Length
{{ length_guidance }}
{% endif %}

### Match Analysis (`match_analysis`)
Evaluate how well the candidate's verified portfolio matches the target job description (keep lists concise):
- `score`: integer from 0 to 100 reflecting realistic ATS keyword and qualification alignment.
- `matched_keywords`: up to 15 specific skills, qualifications, and requirements from the job description backed by the candidate's portfolio.
- `missing_skills`: up to 8 important requirements in the job description NOT present in the candidate's portfolio (report gaps honestly; never fabricate them into resume sections).
- `tailoring_notes`: up to 4 concise, actionable notes explaining prioritization choices or gaps to address.

Job Description:
{{ job_description }}

Portfolio Data:
{{ portfolio_data }}
"""
)


class ResumePrompt(BasePrompt):
    """Dynamic-section resume generation prompt."""

    def __init__(self):
        super().__init__(template=TEMPLATE)


RESUME_PROMPT = ResumePrompt()
