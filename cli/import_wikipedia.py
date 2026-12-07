#!/usr/bin/env python3
"""
PilotMD Wikipedia Importer

Fetches a Wikipedia article by URL via the MediaWiki API, converts its content
to clean Markdown, downloads article images locally, and saves the result into
the markdown/ folder ready for ./make-pdb.sh.
"""

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple

USER_AGENT = "PilotMD/1.0 (Palm OS Markdown Reader; +https://github.com/PilotMD)"

SKIP_CLASSES = {
    "navbox",
    "vertical-navbox",
    "reflist",
    "references",
    "mw-editsection",
    "toc",
    "sistersitebox",
    "metadata",
    "ambox",
    "tmbox",
    "ombox",
    "cmbox",
    "hatnote",
    "noprint",
    "mw-empty-elt",
    "shortdescription",
    "portal",
    "mbox-small",
    "mw-jump-link",
    "catlinks",
    "printfooter",
    "authority-control",
}

STOP_SECTIONS = {
    "references",
    "external links",
    "see also",
    "further reading",
    "notes",
    "bibliography",
    "footnotes",
    "citations",
    "einzelnachweise",
    "weblinks",
    "siehe auch",
    "literatur",
}


def parse_wikipedia_url(url: str) -> Tuple[str, str]:
    """Return (host, page_title) from a Wikipedia URL."""
    parsed = urllib.parse.urlparse(url.strip())
    if not parsed.netloc or "wikipedia.org" not in parsed.netloc:
        raise ValueError(f"Not a valid Wikipedia URL: {url}")

    host = parsed.netloc.replace(".m.wikipedia.org", ".wikipedia.org")
    path = parsed.path

    if "/wiki/" in path:
        title = path.split("/wiki/", 1)[1]
    else:
        qs = urllib.parse.parse_qs(parsed.query)
        if "title" in qs and qs["title"]:
            title = qs["title"][0]
        else:
            raise ValueError(f"Could not extract article title from URL: {url}")

    title = urllib.parse.unquote(title).strip("/")
    if not title:
        raise ValueError(f"Empty article title in URL: {url}")
    return host, title


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_image(url: str, dest_dir: Path, index: int) -> Optional[str]:
    """Download an image into dest_dir and return its filename, or None on failure."""
    if url.startswith("//"):
        url = "https:" + url
    if not url.startswith(("http://", "https://")):
        return None

    # Skip raw SVGs (sips/Pillow handle raster thumbnails better)
    path_lower = urllib.parse.urlparse(url).path.lower()
    if path_lower.endswith(".svg"):
        return None

    ext = ".jpg"
    for candidate in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        if path_lower.endswith(candidate):
            ext = ".jpg" if candidate == ".jpeg" else candidate
            break

    filename = f"img_{index:02d}{ext}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    out_path = dest_dir / filename

    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        if len(data) < 256:
            return None
        out_path.write_bytes(data)
        return filename
    except Exception:
        return None


def slugify(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-")
    return slug[:60] or "wikipedia-article"


class WikipediaHTMLToMarkdown(HTMLParser):
    """Lightweight HTML-to-Markdown converter tailored for MediaWiki parse HTML."""

    def __init__(self, img_dir: Path, img_rel_prefix: str, max_images: int = 6):
        super().__init__(convert_charrefs=True)
        self.img_dir = img_dir
        self.img_rel_prefix = img_rel_prefix
        self.max_images = max_images

        self.md_blocks: List[str] = []
        self.downloaded_images: List[str] = []
        self.seen_img_urls: set = set()

        self.skip_depth = 0
        self.stop_parsing = False
        self.in_infobox = 0
        self.in_table = 0
        self.in_figure = 0
        self.in_figcaption = False

        self.cur_tag: Optional[str] = None
        self.buf: List[str] = []
        self.caption_buf: List[str] = []
        self.pending_img_idx: Optional[int] = None

        self.list_stack: List[Tuple[str, int]] = []  # ('ul'|'ol', counter)
        self.in_blockquote = False
        self.bold_depth = 0
        self.italic_depth = 0
        self.code_depth = 0
        self.sup_ref_depth = 0

    def _has_skip_class(self, attrs_dict: Dict[str, str]) -> bool:
        classes = set(attrs_dict.get("class", "").split())
        if classes & SKIP_CLASSES:
            return True
        role = attrs_dict.get("role", "")
        if role in ("navigation", "note"):
            return True
        return False

    def _clean_text(self, s: str) -> str:
        s = re.sub(r"\s+", " ", s)
        s = re.sub(r"\[\d+\]", "", s)
        s = re.sub(r"\s+([,.;:!?])", r"\1", s)
        return s.strip()

    def _flush_buf(self) -> str:
        text = self._clean_text("".join(self.buf))
        self.buf = []
        return text

    def _maybe_add_image(self, attrs_dict: Dict[str, str]) -> None:
        if len(self.downloaded_images) >= self.max_images:
            return

        src = attrs_dict.get("src", "").strip()
        if not src:
            return

        # Filter out small icons, math formulas, and UI badges
        try:
            w = int(attrs_dict.get("width", "0") or "0")
            h = int(attrs_dict.get("height", "0") or "0")
        except ValueError:
            w, h = 0, 0
        if (w and w < 60) or (h and h < 45):
            return

        lower = src.lower()
        if any(
            skip in lower
            for skip in (
                "icon",
                "logo",
                "flag_of_",
                "commons-logo",
                "wikibooks",
                "wiktionary",
                "symbol_",
                "question_book",
                "ambox",
                "edit-clear",
                "/math/",
            )
        ):
            return

        if src in self.seen_img_urls:
            return
        self.seen_img_urls.add(src)

        idx = len(self.downloaded_images) + 1
        fname = download_image(src, self.img_dir, idx)
        if not fname:
            return

        self.downloaded_images.append(fname)
        alt = self._clean_text(attrs_dict.get("alt", ""))
        if len(alt) > 80:
            alt = alt[:77] + "..."
        rel_path = f"{self.img_rel_prefix}/{fname}"
        self.md_blocks.append(f"![{alt}]({rel_path})")
        self.pending_img_idx = len(self.md_blocks) - 1

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if self.stop_parsing:
            return

        attrs_dict = {k: (v or "") for k, v in attrs}
        classes = set(attrs_dict.get("class", "").split())

        if self.skip_depth > 0:
            if tag not in ("img", "br", "hr", "meta", "link", "input"):
                self.skip_depth += 1
            return

        if tag in ("style", "script", "noscript", "audio", "video") or self._has_skip_class(
            attrs_dict
        ):
            self.skip_depth = 1
            return

        if tag == "sup" and ("reference" in classes or "noprint" in classes):
            self.sup_ref_depth += 1
            return

        if tag == "table":
            if "infobox" in classes:
                self.in_infobox += 1
            else:
                self.in_table += 1
            return

        if tag == "figure":
            self.in_figure += 1
            self.pending_img_idx = None
            return

        if tag == "figcaption":
            self.in_figcaption = True
            self.caption_buf = []
            return

        if tag == "img":
            # Allow lead infobox photo and figure/article photos; skip non-infobox table clutter
            if self.in_table == 0:
                self._maybe_add_image(attrs_dict)
            return

        if self.in_infobox > 0 or self.in_table > 0:
            return

        if tag in ("h2", "h3", "h4"):
            self.cur_tag = tag
            self.buf = []
        elif tag == "p":
            self.cur_tag = "p"
            self.buf = []
        elif tag == "blockquote":
            self.in_blockquote = True
        elif tag == "ul":
            self.list_stack.append(("ul", 0))
        elif tag == "ol":
            self.list_stack.append(("ol", 0))
        elif tag == "li":
            if self.list_stack:
                ltype, cnt = self.list_stack[-1]
                self.list_stack[-1] = (ltype, cnt + 1)
            self.cur_tag = "li"
            self.buf = []
        elif tag in ("b", "strong") and self.cur_tag in ("p", "li"):
            if self.bold_depth == 0:
                self.buf.append("**")
            self.bold_depth += 1
        elif tag in ("i", "em") and self.cur_tag in ("p", "li"):
            if self.italic_depth == 0:
                self.buf.append("*")
            self.italic_depth += 1
        elif tag == "code" and self.cur_tag in ("p", "li"):
            if self.code_depth == 0:
                self.buf.append("`")
            self.code_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if self.stop_parsing:
            return

        if self.skip_depth > 0:
            if tag not in ("img", "br", "hr", "meta", "link", "input"):
                self.skip_depth -= 1
            return

        if tag == "sup" and self.sup_ref_depth > 0:
            self.sup_ref_depth -= 1
            return

        if tag == "table":
            if self.in_infobox > 0:
                self.in_infobox -= 1
            elif self.in_table > 0:
                self.in_table -= 1
            return

        if tag == "figcaption" and self.in_figcaption:
            self.in_figcaption = False
            cap = self._clean_text("".join(self.caption_buf))
            if cap and self.pending_img_idx is not None:
                if len(cap) > 90:
                    cap = cap[:87] + "..."
                # Replace empty/generic alt with cleaner figure caption
                m = re.match(r"^!\[[^\]]*\]\(([^)]+)\)$", self.md_blocks[self.pending_img_idx])
                if m:
                    self.md_blocks[self.pending_img_idx] = f"![{cap}]({m.group(1)})"
            self.caption_buf = []
            return

        if tag == "figure" and self.in_figure > 0:
            self.in_figure -= 1
            self.pending_img_idx = None
            return

        if self.in_infobox > 0 or self.in_table > 0:
            return

        if tag in ("b", "strong") and self.bold_depth > 0:
            self.bold_depth -= 1
            if self.bold_depth == 0:
                self.buf.append("**")
        elif tag in ("i", "em") and self.italic_depth > 0:
            self.italic_depth -= 1
            if self.italic_depth == 0:
                self.buf.append("*")
        elif tag == "code" and self.code_depth > 0:
            self.code_depth -= 1
            if self.code_depth == 0:
                self.buf.append("`")
        elif tag in ("h2", "h3", "h4") and self.cur_tag == tag:
            heading = self._flush_buf()
            self.cur_tag = None
            if heading.lower() in STOP_SECTIONS:
                self.stop_parsing = True
                return
            if heading:
                prefix = "##" if tag == "h2" else "###"
                self.md_blocks.append(f"{prefix} {heading}")
        elif tag == "p" and self.cur_tag == "p":
            text = self._flush_buf()
            self.cur_tag = None
            self.bold_depth = self.italic_depth = self.code_depth = 0
            if text:
                if self.in_blockquote:
                    self.md_blocks.append(f"> {text}")
                else:
                    self.md_blocks.append(text)
        elif tag == "blockquote":
            self.in_blockquote = False
        elif tag == "li" and self.cur_tag == "li":
            text = self._flush_buf()
            self.cur_tag = None
            self.bold_depth = self.italic_depth = self.code_depth = 0
            if text:
                depth = max(0, len(self.list_stack) - 1)
                indent = "  " * min(depth, 2)
                if self.list_stack and self.list_stack[-1][0] == "ol":
                    num = self.list_stack[-1][1]
                    self.md_blocks.append(f"{indent}{num}. {text}")
                else:
                    self.md_blocks.append(f"{indent}- {text}")
        elif tag in ("ul", "ol") and self.list_stack:
            self.list_stack.pop()

    def handle_data(self, data: str) -> None:
        if self.stop_parsing or self.skip_depth > 0 or self.sup_ref_depth > 0:
            return
        if self.in_figcaption:
            self.caption_buf.append(data)
            return
        if self.in_infobox > 0 or self.in_table > 0:
            return
        if self.cur_tag in ("h2", "h3", "h4", "p", "li"):
            self.buf.append(data)


def import_wikipedia(url: str, output_dir: Path, max_images: int = 6) -> Path:
    host, page_title = parse_wikipedia_url(url)
    api_url = (
        f"https://{host}/w/api.php?action=parse"
        f"&page={urllib.parse.quote(page_title)}"
        f"&prop=text|displaytitle&format=json&redirects=1"
    )

    print(f"Fetching Wikipedia article: {page_title} ({host})...")
    payload = fetch_json(api_url)
    if "error" in payload:
        raise RuntimeError(f"Wikipedia API error: {payload['error'].get('info', payload['error'])}")

    parse_data = payload["parse"]
    raw_title = re.sub(r"<[^>]+>", "", parse_data.get("displaytitle") or parse_data["title"])
    html_text = parse_data["text"]["*"]

    slug = slugify(raw_title)
    img_rel_prefix = f"images/{slug}"
    img_dir = output_dir / img_rel_prefix

    parser = WikipediaHTMLToMarkdown(
        img_dir=img_dir, img_rel_prefix=img_rel_prefix, max_images=max_images
    )
    parser.feed(html_text)

    md_lines = [f"# {raw_title}", ""]
    for blk in parser.md_blocks:
        md_lines.append(blk)
        md_lines.append("")

    output_dir.mkdir(parents=True, exist_ok=True)
    out_md = output_dir / f"{slug}.md"
    out_md.write_text("\n".join(md_lines).strip() + "\n", encoding="utf-8")

    print(
        f"Saved: {out_md} ({len(parser.md_blocks)} blocks, "
        f"{len(parser.downloaded_images)} image(s))"
    )
    return out_md


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Import a Wikipedia article (with images) into PilotMD Markdown."
    )
    ap.add_argument("url", help="Wikipedia article URL (e.g. https://en.wikipedia.org/wiki/PalmPilot)")
    ap.add_argument(
        "-o",
        "--output-dir",
        default="markdown",
        help="Target markdown directory (default: markdown)",
    )
    ap.add_argument(
        "--max-images",
        type=int,
        default=6,
        help="Maximum number of images to download (default: 6)",
    )
    args = ap.parse_args()

    try:
        import_wikipedia(args.url, Path(args.output_dir), max_images=args.max_images)
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
