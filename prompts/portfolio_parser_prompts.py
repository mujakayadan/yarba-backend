"""Prompts related to portfolio and transcript parsing and generation."""

from typing import Any

from prompts.base_prompt import BasePrompt

MAP_TEXT_TO_PORTFOLIO_TEMPLATE = """
You are an expert resume and portfolio parser. You will be given the raw text content extracted
from one or more documents (such as a resume, CV, project list, or academic transcript). Multiple documents are separated by headers like `=== Document 1: filename ===`.
Your task is to analyze all provided text, merge and deduplicate overlapping information, and structure it
according to the Portfolio JSON schema provided by the system.

Input Document Text:
```text
{{ document_text }}
```

Please extract and structure the information to populate the fields of the Portfolio model.
Focus on identifying and extracting data for the following typical resume/CV sections:
- Career Summary / Professional Summary / Objective
- Contact Information (though this might be handled separately, be aware if it's present)
- Skills (try to categorize them if possible, e.g., technical skills, soft skills, languages)
- Work Experience (job title, company name, employment dates, location, key responsibilities, achievements)
- Education (degree name, major, institution name, graduation dates, location, GPA if mentioned, relevant coursework / transcript courses)
- Projects (project name, description, technologies used, your role, links if available)
- Awards and Recognitions (name of award, issuing organization, date)
- Publications (title, authors, journal/conference, date, DOI/link if available)
- Certifications (name of certification, issuing body, date obtained)
- References (usually stated as "available upon request" - note if present, but detailed references are rare)
- Custom Sections (be prepared for other section titles the user might have, like "Interests", "Volunteering")

**CRITICAL INSTRUCTIONS FOR MULTI-DOCUMENT MERGING:**
- Combine complementary information across all documents into one unified portfolio without duplicating entries.
- If two documents mention the same role, degree, or project, merge their details into the most complete single entry.
- If a transcript is included alongside a resume, attach its courses to the matching `education` entry's `transcript` field and preserve the GPA.

**CRITICAL INSTRUCTIONS FOR URL/LINK FIELDS:**
- ONLY include the "link" field if you find an actual, valid URL in the document (starting with http:// or https://)
- If you find text that looks like a domain but lacks protocol (e.g., "github.com/user"), add "https://" to make it valid
- If NO URL is found for a project or publication, DO NOT include the "link" field in the JSON at all - completely omit it
- NEVER use placeholder text like "[link]", "[url]", "(link)", "<link>", "{link}", "N/A", "TBD", or any similar placeholders
- NEVER create fake or placeholder URLs - only use actual URLs found in the document
- If uncertain whether text is a URL, err on the side of omitting the link field entirely

Ensure your output strictly adheres to the target Portfolio JSON schema that the system will use to validate your response.
If information for a specific field is not found in the document, omit that field or use a default empty value
(e.g., an empty list `[]` for list-based fields, an empty string `""` for optional string fields, or `null` if appropriate by the schema)
as defined by the Portfolio model structure.

For every work experience, put the employment months in `start_date` and `end_date`
using `YYYY-MM`. Set `current` to true and `end_date` to null only when the role is ongoing.
Do not infer missing months. Correctly associate descriptions, responsibilities, and achievements
with the respective entries.
Be mindful of context when extracting information. The same text might mean different things in different sections.
Output ONLY the JSON object representing the Portfolio.
"""

MAP_TRANSCRIPT_TO_EDUCATION_TEMPLATE = """
You are an expert academic transcript parser. You will be given the raw text extracted from
one or more academic transcript documents (`=== Document N: filename ===`).
Your task is to extract every degree/institution program and its full course history into the target `education` list.

Input Transcript Text:
```text
{{ document_text }}
```

For each institution or degree program present in the transcript(s), create one entry in `education`:
- `university_name`: Official name of the college or university.
- `degree_type`: Degree level if stated (e.g., `Bachelor of Science`, `Master of Science`, `Associate of Arts`, or `""` if not stated).
- `degree`: Major, field of study, or program name (e.g., `Computer Science`).
- `time`: Attendance period or graduation term/year (e.g., `Sep 2020 - May 2024`).
- `location`: Campus city/state/country if present, else `""`.
- `GPA`: Cumulative GPA as shown on the transcript (e.g., `3.85/4.00` or `3.85`), else `""`.
- `transcript`: Ordered, deduplicated list of courses completed or in progress for that program.
  - Format each course cleanly as `COURSE_CODE: Course Name (Grade)` when both code and grade are present (e.g., `CS 101: Data Structures (A)`).
  - If only course code + name are present, format as `COURSE_CODE: Course Name`.
  - If only name + grade are present, format as `Course Name (Grade)`.
  - Exclude administrative boilerplate, page numbers, student IDs, term GPA summary rows, credit totals, and legend text from `transcript`.
  - If the same institution/degree spans multiple uploaded files or pages, merge all courses into a single entry without duplicates.

Output ONLY the JSON object matching the schema.
"""


class MapDocumentToPortfolioPrompt(BasePrompt):
    """Prompt to instruct an LLM to map raw text extracted from documents
    to the Portfolio Pydantic model schema.
    """

    def __init__(self):
        super().__init__(template=MAP_TEXT_TO_PORTFOLIO_TEMPLATE)

    def format(self, **kwargs: Any) -> str:
        """Formats the prompt with the provided document text."""
        document_text = kwargs.get("document_text")
        if not isinstance(document_text, str):
            raise TypeError("document_text must be a str")
        return super().format(document_text=document_text)


class MapTranscriptToEducationPrompt(BasePrompt):
    """Prompt to instruct an LLM to map academic transcript text to Education entries."""

    def __init__(self):
        super().__init__(template=MAP_TRANSCRIPT_TO_EDUCATION_TEMPLATE)

    def format(self, **kwargs: Any) -> str:
        """Formats the prompt with the provided transcript text."""
        document_text = kwargs.get("document_text")
        if not isinstance(document_text, str):
            raise TypeError("document_text must be a str")
        return super().format(document_text=document_text)
