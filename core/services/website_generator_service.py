"""Website generator service for creating static portfolio websites."""

import json
import os
from io import BytesIO
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from PIL import Image, ImageDraw, ImageFont

from config.logging_config import get_logger
from config.settings import settings
from core.utils.storage import get_storage_provider

from ..models.portfolio import Portfolio, PortfolioSection
from ..models.portfolio_website import WebsiteConfig
from ..models.profile import Profile
from ..models.user import User


class WebsiteGeneratorService:
    """Service for generating static website files from portfolio data."""

    def __init__(self):
        """Initialize the website generator service."""
        self.logger = get_logger(self.__class__.__name__)
        self.settings = settings
        self.templates_dir = Path("templates/websites")
        self._ensure_templates_dir()

        # Initialize Jinja2 environment
        self.env = Environment(
            loader=FileSystemLoader(str(self.templates_dir)),
            autoescape=select_autoescape(["html", "xml"]),
        )

    def _ensure_templates_dir(self):
        """Ensure the templates directory exists."""
        self.templates_dir.mkdir(parents=True, exist_ok=True)

    async def generate_website(
        self,
        portfolio: Portfolio,
        subdomain: str,
        user: User | None = None,
        profile: Profile | None = None,
        config: WebsiteConfig | None = None,
    ) -> dict[str, Any]:
        """Generate website files from portfolio data.

        Args:
            portfolio: Portfolio data
            subdomain: The subdomain for the website (used for generating full URLs)
            user: User data (optional)
            profile: Profile data (optional)
            config: Website configuration (optional)

        Returns:
            Dict[str, str]: Dictionary mapping file paths to file content
        """
        if not config:
            config = WebsiteConfig()

        # Prepare context data
        context = self._prepare_context(portfolio, subdomain, user, profile, config)

        # Generate files
        files: dict[str, Any] = {}

        # Generate HTML files
        files.update(await self._generate_html_files(context, config))

        # Generate CSS files
        files.update(await self._generate_css_files(context, config))

        # Generate JavaScript files
        files.update(await self._generate_js_files(context, config))

        # Generate manifest and other metadata files
        files.update(await self._generate_metadata_files(context, config))

        # Copy all static assets from the theme directory (excluding processed templates)
        files.update(await self._copy_theme_assets(config))

        files.update(await self._generate_favicon_files(profile, config))

        if config.chatbot_enabled:
            files.update(self._copy_chatbot_assets())

        if config.analytics_enabled:
            files.update(self._copy_analytics_assets())
            if isinstance(files.get("index.html"), str):
                files["index.html"] = self._inject_analytics_snippet(
                    files["index.html"], context["analytics"]
                )

        if config.blog_enabled:
            files.update(self._generate_blog_files(context, config))

        self.logger.info(f"Generated {len(files)} files for portfolio website")
        return files

    def _prepare_context(
        self,
        portfolio: Portfolio,
        subdomain: str,
        user: User | None,
        profile: Profile | None,
        config: WebsiteConfig,
    ) -> dict[str, Any]:
        """Prepare template context from portfolio data.

        Args:
            portfolio: Portfolio data
            subdomain: The subdomain for the website
            user: User data
            profile: Profile data
            config: Website configuration

        Returns:
            Dict: Template context
        """
        # Extract basic info
        personal_info = None
        if profile and profile.personal_information:
            profile_picture_url = None
            if profile.profile_picture_key:
                if self.settings.storage.cloudfront_domain:
                    profile_picture_url = f"https://{self.settings.storage.cloudfront_domain}/{profile.profile_picture_key}"
                else:
                    # Fallback or alternative logic if CloudFront is not configured
                    profile_picture_url = profile.profile_picture_key

            personal_info = {
                "full_name": profile.personal_information.full_name,
                "email": profile.personal_information.email,
                "phone": profile.personal_information.phone,
                "address": profile.personal_information.address,
                "linkedin": profile.personal_information.linkedin,
                "github": profile.personal_information.github,
                "website": profile.personal_information.website,
                "profile_picture_key": profile_picture_url,
            }

        # Derive website template context cleanly from dynamic portfolio.sections
        enabled_dynamic = [s for s in portfolio.sections if s.enabled]

        def _first_by_layout_or_title(
            layout: str, keywords: tuple[str, ...]
        ) -> PortfolioSection | None:
            for s in enabled_dynamic:
                lower = s.title.lower()
                if any(kw in lower for kw in keywords):
                    return s
            for s in enabled_dynamic:
                if s.layout == layout:
                    return s
            return None

        sections: dict[str, Any] = {
            "dynamic": [s.model_dump(mode="json") for s in enabled_dynamic]
        }

        if "about" in config.enabled_sections:
            summary_sec = _first_by_layout_or_title(
                "summary", ("summary", "about", "profile")
            )
            sections["about"] = {
                "career_summary": summary_sec.text if summary_sec else "",
                "job_title": "Professional",
                "job_titles": [],
                "years_experience": "",
            }

        if "experience" in config.enabled_sections:
            exp_sec = _first_by_layout_or_title(
                "timeline", ("experience", "work", "employment")
            )
            sections["experience"] = [
                {
                    "job_title": entry.title,
                    "company": entry.subtitle,
                    "location": entry.location,
                    "time": entry.period,
                    "start_date": entry.start_date,
                    "end_date": entry.end_date,
                    "current": entry.current,
                    "responsibilities": entry.bullets,
                }
                for entry in (exp_sec.entries if exp_sec else [])
            ]

        if "education" in config.enabled_sections:
            edu_sec = _first_by_layout_or_title("timeline", ("education", "academic"))
            sections["education"] = [
                {
                    "degree_type": "",
                    "degree": entry.title,
                    "university_name": entry.subtitle,
                    "time": entry.period,
                    "location": entry.location,
                    "gpa": entry.meta,
                    "transcript": entry.bullets,
                }
                for entry in (edu_sec.entries if edu_sec else [])
            ]

        if "skills" in config.enabled_sections:
            skills_sec = _first_by_layout_or_title(
                "grouped_tags", ("skill", "competenc", "language")
            )
            sections["skills"] = [
                {"category": grp.label, "skills": grp.tags}
                for grp in (skills_sec.groups if skills_sec else [])
            ]

        if "projects" in config.enabled_sections:
            proj_sec = _first_by_layout_or_title("bullets", ("project",))
            sections["projects"] = [
                {
                    "name": entry.title,
                    "bullet_points": entry.bullets,
                    "date": entry.period,
                    "link": entry.url,
                }
                for entry in (proj_sec.entries if proj_sec else [])
            ]

        if "awards" in config.enabled_sections:
            award_sec = _first_by_layout_or_title("bullets", ("award", "honor"))
            sections["awards"] = [
                {
                    "name": entry.title,
                    "explanation": entry.description or entry.subtitle,
                }
                for entry in (award_sec.entries if award_sec else [])
            ]

        if "publications" in config.enabled_sections:
            pub_sec = _first_by_layout_or_title("bullets", ("publication", "paper"))
            sections["publications"] = [
                {
                    "name": entry.title,
                    "publisher": entry.subtitle,
                    "link": entry.url or "",
                    "time": entry.period,
                }
                for entry in (pub_sec.entries if pub_sec else [])
            ]

        return {
            "personal_info": personal_info,
            "sections": sections,
            "portfolio_sections": [
                s.model_dump() for s in (portfolio.sections or []) if s.enabled
            ],
            "config": {
                "theme": config.theme,
                "primary_color": config.primary_color,
                "secondary_color": config.secondary_color,
                "enabled_sections": config.enabled_sections,
                "section_order": config.section_order,
                "social_media_enabled": config.social_media_enabled,
                "contact_form_enabled": config.contact_form_enabled,
                "chatbot_enabled": config.chatbot_enabled,
                "meta_title": config.meta_title,
                "meta_description": config.meta_description,
                "meta_keywords": config.meta_keywords,
            },
            "chat": self._build_chat_context(config, personal_info, subdomain),
            "analytics": self._build_analytics_context(config, subdomain, "portfolio"),
            "blog_analytics": self._build_analytics_context(config, subdomain, "blog"),
            "site_info": {
                "title": config.meta_title
                or (
                    personal_info.get("full_name", "Portfolio")
                    if personal_info
                    else "Portfolio"
                ),
                "description": config.meta_description
                or "Professional portfolio website",
                "keywords": config.meta_keywords,
                "url": f"https://{subdomain}.{os.getenv('VERCEL_DOMAIN_NAME', 'yarba.app')}",
                "subdomain": subdomain,
                "owner_id": str(user.id) if user and user.id else None,
            },
        }

    def _build_chat_context(
        self,
        config: WebsiteConfig,
        personal_info: dict[str, Any] | None,
        subdomain: str,
    ) -> dict[str, Any]:
        """Build chatbot widget configuration for templates."""
        full_name = (
            personal_info.get("full_name", "Portfolio Owner")
            if personal_info
            else "Portfolio Owner"
        )
        default_welcome = (
            f"Hi! I'm {full_name}'s AI assistant. "
            "Feel free to ask me anything about my experience, skills, or projects!"
        )
        api_base = self.settings.public_api_base_url
        return {
            "enabled": config.chatbot_enabled,
            "api_url": f"{api_base}/api/v1/public/portfolio/chat",
            "subdomain": subdomain,
            "full_name": full_name,
            "avatar_url": personal_info.get("profile_picture_key")
            if personal_info
            else None,
            "welcome_message": config.chatbot_welcome_message or default_welcome,
            "primary_color": config.primary_color,
            "secondary_color": config.secondary_color,
            "store_conversations": config.chatbot_store_conversations,
        }

    def _build_analytics_context(
        self,
        config: WebsiteConfig,
        subdomain: str,
        site: str,
    ) -> dict[str, Any]:
        """Build analytics beacon configuration for portfolio or hosted blog pages."""
        api_base = self.settings.public_api_base_url
        return {
            "enabled": config.analytics_enabled,
            "apiUrl": f"{api_base}/api/v1/public/portfolio/events",
            "subdomain": subdomain.lower(),
            "site": site,
        }

    def _copy_analytics_assets(self) -> dict[str, str]:
        """Copy shared privacy-friendly analytics beacon script into the bundle."""
        script_path = self.templates_dir / "shared" / "analytics.js"
        if not script_path.exists():
            return {}
        return {"analytics.js": script_path.read_text(encoding="utf-8")}

    @staticmethod
    def _inject_analytics_snippet(html: str, analytics_cfg: dict[str, Any]) -> str:
        """Auto-wire analytics.js into any generated portfolio theme index.html."""
        if "YARBA_ANALYTICS_CONFIG" in html:
            return html
        snippet = (
            f"<script>window.YARBA_ANALYTICS_CONFIG = {json.dumps(analytics_cfg)};</script>\n"
            '<script src="analytics.js" defer></script>\n'
        )
        if "</body>" in html:
            return html.replace("</body>", f"{snippet}</body>", 1)
        return html + snippet

    def _generate_blog_files(
        self,
        context: dict[str, Any],
        config: WebsiteConfig,
    ) -> dict[str, str]:
        """Generate multi-theme hosted blog HTML & CSS under /blog/."""
        blog_dir = self.templates_dir / "blog"
        if not blog_dir.exists():
            return {}

        published_posts = [
            {
                "slug": post.slug.strip("/"),
                "title": post.title,
                "summary": post.summary,
                "content": post.content,
                "paragraphs": [
                    p.strip() for p in post.content.split("\n\n") if p.strip()
                ]
                or ([post.content.strip()] if post.content.strip() else []),
                "published_at": post.published_at,
                "tags": post.tags,
            }
            for post in config.blog_posts
            if post.published and post.slug.strip("/")
        ]

        owner_name = (
            context.get("personal_info", {}).get("full_name")
            if isinstance(context.get("personal_info"), dict)
            else None
        ) or context["site_info"]["title"]

        blog_context = {
            **context,
            "blog": {
                "theme": config.blog_theme,
                "title": config.blog_title or f"{owner_name} — Notes",
                "tagline": config.blog_tagline
                or "Essays, research notes, and project write-ups.",
                "posts": published_posts,
            },
        }

        blog_files: dict[str, str] = {}
        index_tpl = self.env.get_template("blog/index.html")
        post_tpl = self.env.get_template("blog/post.html")
        blog_files["blog/index.html"] = index_tpl.render(**blog_context)
        blog_files["blog/style.css"] = (blog_dir / "style.css").read_text(
            encoding="utf-8"
        )
        for post in published_posts:
            blog_files[f"blog/{post['slug']}/index.html"] = post_tpl.render(
                **{**blog_context, "post": post}
            )
        return blog_files

    def _copy_chatbot_assets(self) -> dict[str, str]:
        """Copy shared chatbot static assets into the deploy bundle."""
        assets: dict[str, str] = {}
        shared_dir = self.templates_dir / "shared"

        for filename in ("chatbot.css", "chatbot.js"):
            file_path = shared_dir / filename
            if file_path.exists():
                assets[filename] = file_path.read_text(encoding="utf-8")

        return assets

    async def _generate_html_files(
        self, context: dict, config: WebsiteConfig
    ) -> dict[str, str]:
        """Generate HTML files."""
        files = {}

        try:
            # Main index.html
            template = self.env.get_template(f"themes/{config.theme}/index.html")
            files["index.html"] = template.render(**context)

            # Generate individual section pages if needed
            for section in config.enabled_sections:
                if section == "contact" and config.contact_form_enabled:
                    try:
                        contact_template = self.env.get_template(
                            f"themes/{config.theme}/contact.html"
                        )
                        files["contact.html"] = contact_template.render(**context)
                    except Exception:
                        # Contact page template not found, skip
                        pass

        except Exception as e:
            self.logger.warning(
                f"Template not found for theme {config.theme}, falling back to modern: {e}"
            )
            files["index.html"] = self.env.get_template(
                "themes/modern/index.html"
            ).render(**context)

        policy_base = self.settings.frontend_url.rstrip("/")
        policy_links = (
            '<footer aria-label="Yarba policies" style="padding:1rem;text-align:center">'
            f'<a href="{policy_base}/report">Report abuse</a> · '
            f'<a href="{policy_base}/acceptable-use">Acceptable use</a> · '
            f'<a href="{policy_base}/site-privacy">Visitor privacy</a>'
            "</footer>"
        )
        for filename, html in files.items():
            files[filename] = html.replace("</body>", f"{policy_links}</body>")
        return files

    async def _generate_css_files(
        self, context: dict, config: WebsiteConfig
    ) -> dict[str, str]:
        """Generate CSS files."""
        files = {}

        try:
            # Main stylesheet
            css_template = self.env.get_template(f"themes/{config.theme}/style.css")
            files["style.css"] = css_template.render(**context)

        except Exception as e:
            self.logger.warning(
                f"CSS template not found for theme {config.theme}, falling back to modern: {e}"
            )
            files["style.css"] = self.env.get_template(
                "themes/modern/style.css"
            ).render(**context)

        return files

    async def _generate_js_files(
        self, context: dict, config: WebsiteConfig
    ) -> dict[str, str]:
        """Generate JavaScript files."""
        files = {}

        try:
            # Main JavaScript file
            js_template = self.env.get_template(f"themes/{config.theme}/script.js")
            files["script.js"] = js_template.render(**context)

        except Exception:
            files["script.js"] = self.env.get_template(
                "themes/modern/script.js"
            ).render(**context)

        return files

    async def _generate_metadata_files(
        self, context: dict, config: WebsiteConfig
    ) -> dict[str, str]:
        """Generate metadata files like manifest, robots.txt, etc."""
        files = {}

        # robots.txt
        if context["site_info"].get("url"):
            files["robots.txt"] = f"""User-agent: *
Allow: /

Sitemap: {context["site_info"]["url"]}/sitemap.xml
"""
        else:
            files["robots.txt"] = """User-agent: *
Allow: /
"""

        # sitemap.xml
        files["sitemap.xml"] = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>{context["site_info"].get("url", "")}</loc>
    <changefreq>weekly</changefreq>
    <priority>1.0</priority>
  </url>
</urlset>
"""

        # manifest.json for PWA
        files["manifest.json"] = json.dumps(
            {
                "name": context["site_info"]["title"],
                "short_name": context["site_info"]["title"],
                "description": context["site_info"]["description"],
                "start_url": "/",
                "display": "standalone",
                "theme_color": config.primary_color,
                "background_color": "#ffffff",
                "icons": [
                    {
                        "src": "/favicon.webp",
                        "sizes": "32x32",
                        "type": "image/webp",
                    },
                    {
                        "src": "/apple-touch-icon.webp",
                        "sizes": "180x180",
                        "type": "image/webp",
                    },
                ],
            },
            indent=2,
        )

        return files

    async def _generate_favicon_files(
        self,
        profile: Profile | None,
        config: WebsiteConfig,
    ) -> dict[str, Any]:
        """Build favicon assets from the profile picture or a themed initial."""
        full_name = (
            profile.personal_information.full_name
            if profile
            and profile.personal_information
            and profile.personal_information.full_name
            else "Portfolio"
        )
        initial = full_name.strip()[:1].upper() or "P"
        background = self._parse_hex_color(config.primary_color)

        source_image: Image.Image | None = None
        if profile and profile.profile_picture_key:
            try:
                storage = get_storage_provider()
                image_bytes = await storage.get_file(profile.profile_picture_key)
                source_image = Image.open(BytesIO(image_bytes))
                source_image.load()
            except Exception as exc:
                self.logger.warning(
                    "Failed to load profile picture for favicon generation: %s",
                    exc,
                )

        favicon_bytes = self._build_favicon_image(
            source_image,
            initial=initial,
            background=background,
            size=32,
        )
        apple_touch_bytes = self._build_favicon_image(
            source_image,
            initial=initial,
            background=background,
            size=180,
        )

        return {
            "favicon.webp": {"content": favicon_bytes, "binary": True},
            "apple-touch-icon.webp": {"content": apple_touch_bytes, "binary": True},
        }

    @staticmethod
    def _parse_hex_color(color: str) -> tuple[int, int, int]:
        """Parse a hex color string into an RGB tuple."""
        normalized = color.strip().lstrip("#")
        if len(normalized) == 3:
            normalized = "".join(ch * 2 for ch in normalized)
        if len(normalized) != 6:
            return (145, 94, 255)
        try:
            return (
                int(normalized[0:2], 16),
                int(normalized[2:4], 16),
                int(normalized[4:6], 16),
            )
        except ValueError:
            return (145, 94, 255)

    @staticmethod
    def _square_crop(image: Image.Image) -> Image.Image:
        """Crop an image to a centered square."""
        width, height = image.size
        side = min(width, height)
        left = (width - side) // 2
        top = (height - side) // 2
        return image.crop((left, top, left + side, top + side))

    def _build_favicon_image(
        self,
        source_image: Image.Image | None,
        *,
        initial: str,
        background: tuple[int, int, int],
        size: int,
    ) -> bytes:
        """Create a square favicon image as WebP bytes."""
        if source_image is not None:
            image = source_image.convert("RGBA")
            image = self._square_crop(image)
            image = image.resize((size, size), Image.Resampling.LANCZOS)
        else:
            image = Image.new("RGBA", (size, size), (*background, 255))
            draw = ImageDraw.Draw(image)
            font_size = max(size // 2, 12)
            font: ImageFont.FreeTypeFont | ImageFont.ImageFont
            try:
                font = ImageFont.truetype("arial.ttf", font_size)
            except OSError:
                font = ImageFont.load_default()
            bbox = draw.textbbox((0, 0), initial, font=font)
            text_width = bbox[2] - bbox[0]
            text_height = bbox[3] - bbox[1]
            draw.text(
                ((size - text_width) / 2 - bbox[0], (size - text_height) / 2 - bbox[1]),
                initial,
                fill=(255, 255, 255, 255),
                font=font,
            )

        buffer = BytesIO()
        image.save(buffer, format="WEBP", quality=85)
        return buffer.getvalue()

    async def _copy_theme_assets(self, config: WebsiteConfig) -> dict[str, Any]:
        """Copy all static assets from the theme directory, excluding processed template files."""
        files: dict[str, Any] = {}

        theme_dir = self.templates_dir / f"themes/{config.theme}"

        if not theme_dir.exists():
            self.logger.warning(f"Theme directory not found: {theme_dir}")
            return files

        # Files that are processed as templates and should not be copied as static assets
        template_files = {"index.html", "style.css", "script.js", "contact.html"}

        # Copy all files from theme directory except template files
        for file_path in theme_dir.rglob("*"):
            if file_path.is_file():
                # Skip template files that are processed by Jinja2
                if file_path.name in template_files:
                    continue

                # Create relative path for the deployed website
                relative_path = file_path.relative_to(theme_dir)

                try:
                    # Determine if file is text or binary
                    file_extension = file_path.suffix.lower()
                    text_extensions = {
                        ".txt",
                        ".json",
                        ".xml",
                        ".md",
                        ".svg",
                        ".css",
                        ".js",
                        ".html",
                        ".htm",
                    }

                    if file_extension in text_extensions:
                        # Text files
                        with open(file_path, encoding="utf-8") as f:
                            files[str(relative_path)] = f.read()
                    else:
                        # Binary files (images, models, etc.)
                        with open(file_path, "rb") as f:
                            file_content = f.read()
                        # Mark as binary for the deployment service
                        files[str(relative_path)] = {
                            "content": file_content,
                            "binary": True,
                        }

                    self.logger.debug(f"Copied theme asset: {relative_path}")

                except Exception as e:
                    self.logger.warning(f"Failed to copy asset {file_path}: {e}")

        self.logger.info(
            f"Copied {len(files)} static assets from theme '{config.theme}'"
        )
        return files
