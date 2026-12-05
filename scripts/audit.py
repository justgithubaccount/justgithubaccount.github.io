#!/usr/bin/env python3
"""Offline static, navigation, SVG and accidental disclosure checks for a site export."""
import argparse
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit, unquote
import xml.etree.ElementTree as ET

SITE = 'https://justgithubaccount.github.io/'
PROFILE = 'https://github.com/justgithubaccount'
REPOS = {'app-poly-gitops-k8s', 'app-poly-gitops-infra', 'app-poly-gitops-fastapi'}
EVIDENCE = {
    'app-poly-gitops-k8s': {'README.md', 'clusters/dev/kustomization.yaml', 'clusters/smoke/kustomization.yaml', 'docs/architecture.md', 'tests/test_dev_contract.sh', 'scripts/validate_opa_manifests.py'},
    'app-poly-gitops-infra': {'README.md', 'terraform/timeweb/main.tf', '.github/workflows/timeweb-smoke.yaml', 'docs/ARCHITECTURE.md', 'Taskfile.yaml', 'tests/test_ephemeral_smoke.sh'},
    'app-poly-gitops-fastapi': {'README.md', 'app/api.py', 'app/core/llm_client.py', 'tests/test_api.py', 'tests/test_observability.py'},
}
VOID = {'meta', 'link', 'img', 'br', 'hr', 'input', 'source', 'wbr', 'area', 'base', 'col', 'embed', 'param', 'track'}
HTML_TAGS = {'html', 'head', 'meta', 'title', 'link', 'script', 'body', 'a', 'header', 'span', 'nav', 'main', 'section', 'div', 'h1', 'h2', 'h3', 'p', 'ul', 'li', 'ol', 'article', 'img', 'details', 'summary', 'code', 'br', 'footer', 'button'}
HTML_ATTRS = {'lang', 'charset', 'name', 'content', 'property', 'rel', 'href', 'type', 'class', 'id', 'src', 'alt', 'width', 'height', 'loading', 'fetchpriority', 'role', 'open', 'hidden', 'tabindex', 'defer'}
EXPORT_FILES = {'index.html', 'styles.css', 'robots.txt', 'sitemap.xml', 'llms.txt', 'structured-data.json', '.nojekyll', 'assets/favicon.svg', 'assets/orbital.svg', 'assets/orbital.js', 'assets/art-k8s.svg', 'assets/art-infra.svg', 'assets/art-fastapi.svg'}

# Pin reviewed executable bytes independently of the editable export manifest.
ORBITAL_JS_SHA256 = '3d1ed672c1df1d364358f773d71e6f66e094544d8049ccef406a5c3ae09178f0'
# Independently reviewed, exact outbound AI handoff. Rehashing the export cannot change it.
ASK_AI_URL_SHA256 = '4ecf51f919da2666a0df9ece5eb7c731ad46ab8a79c2ebe0cf33e05345c5b086'


# Exact internal hero link map; no arbitrary SVG URLs or event handlers.
ORBITAL_INTERNAL_LINKS = {
    'orbital-k8s-link': ('#k8s', 'GitOps platform'),
    'orbital-infra-link': ('#infra', 'Cloud infrastructure'),
    'orbital-fastapi-link': ('#fastapi', 'Applications and services'),
    'orbital-context-link': ('#context-layer', 'Context Layer, coming soon'),
    'orbital-agents-link': ('#agents-preview', 'AI-assisted operations, coming soon'),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def is_ask_ai_url(url):
    u = urlsplit(url)
    return (u.scheme == 'https' and u.netloc == 'chatgpt.com' and u.path == '/'
            and not u.fragment and u.query.startswith('hints=search&q=')
            and hashlib.sha256(url.encode('utf-8')).hexdigest() == ASK_AI_URL_SHA256)


def public_url(url):
    if is_ask_ai_url(url):
        return True
    if url in (PROFILE, SITE):
        return True
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc != 'github.com' or u.query or u.fragment:
        return False
    parts = u.path.strip('/').split('/')
    if len(parts) < 2 or parts[0] != 'justgithubaccount' or parts[1] not in REPOS:
        return False
    if len(parts) == 2:
        return True
    return len(parts) >= 5 and parts[2] == 'blob' and re.fullmatch('[0-9a-f]{40}', parts[3]) and '/'.join(parts[4:]) in EVIDENCE[parts[1]]


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.ids, self.refs, self.stack, self.headings = set(), [], [], []
        self.json_ld, self.in_script, self.script_body = [], False, ''
        self.canonical, self.robots, self.lang, self.viewport = None, None, None, None
        self.svg_buffer, self.inline_svgs = None, []
        self.local_scripts, self.script_kind = 0, None

    def handle_starttag(self, tag, attrs):
        if tag == 'svg' or self.svg_buffer is not None:
            if self.svg_buffer is None:
                self.svg_buffer = ''
            self.svg_buffer += self.get_starttag_text()
            return
        require(len(attrs) == len(dict(attrs)), 'Duplicate HTML attribute')
        attrs = dict(attrs)
        require(tag in HTML_TAGS, f'Unapproved HTML element: {tag}')
        require(all(k in HTML_ATTRS or k.startswith('aria-') for k in attrs), 'Unapproved HTML attribute')
        if 'src' in attrs:
            u = urlsplit(attrs['src'])
            require(tag in ('img', 'script') and not u.scheme and not u.netloc, 'Only approved local image/script resources are allowed')
        if tag == 'link':
            require(attrs.get('rel') in ('canonical', 'stylesheet', 'icon'), 'Unapproved link resource')
            if attrs.get('rel') != 'canonical':
                u = urlsplit(attrs.get('href', ''))
                require(not u.scheme and not u.netloc, 'Only local stylesheets and icons are allowed')
        if 'id' in attrs:
            require(attrs['id'] not in self.ids, 'Duplicate HTML id')
            self.ids.add(attrs['id'])
        if tag not in VOID:
            self.stack.append(tag)
        if tag == 'html':
            self.lang = attrs.get('lang')
        if tag in {'h1', 'h2', 'h3'}:
            self.headings.append(tag)
        if tag == 'meta' and attrs.get('name') == 'robots':
            self.robots = attrs.get('content')
        if tag == 'meta' and attrs.get('name') == 'viewport':
            self.viewport = attrs.get('content')
        if tag == 'link' and attrs.get('rel') == 'canonical':
            self.canonical = attrs.get('href')
        if tag == 'img':
            require('alt' in attrs and 'width' in attrs and 'height' in attrs, 'Image lacks alternative text or dimensions')
        if tag == 'script':
            if attrs == {'type': 'application/ld+json'}:
                self.script_kind = 'json'
            else:
                require(attrs == {'src': 'assets/orbital.js', 'defer': None}, 'Unapproved executable script')
                self.local_scripts += 1
                require(self.local_scripts == 1, 'Duplicate executable script')
                self.script_kind = 'local'
            self.in_script, self.script_body = True, ''
        for attr in ('href', 'src'):
            if attr in attrs:
                self.refs.append(attrs[attr])

    def handle_startendtag(self, tag, attrs):
        if self.svg_buffer is not None or tag == 'svg':
            require(tag != 'svg', 'Empty inline SVG')
            self.svg_buffer += self.get_starttag_text()
        else:
            self.handle_starttag(tag, attrs)
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.svg_buffer is not None:
            name = {'lineargradient': 'linearGradient', 'radialgradient': 'radialGradient'}.get(tag, tag)
            self.svg_buffer += f'</{name}>'
            if tag == 'svg':
                svg = audit_svg_text(self.svg_buffer, site_hero=True)
                ids = {n.attrib['id'] for n in svg.iter() if 'id' in n.attrib}
                require(not ids & self.ids, 'Duplicate inline SVG/HTML id')
                self.ids.update(ids)
                self.refs.extend(n.attrib['href'] for n in svg.iter() if n.tag.endswith('}a'))
                self.inline_svgs.append(self.svg_buffer)
                self.svg_buffer = None
            return
        if tag in VOID:
            return
        require(self.stack and self.stack[-1] == tag, f'Unbalanced HTML element: {tag}')
        self.stack.pop()
        if tag == 'script':
            self.in_script = False
            if self.script_kind == 'json':
                self.json_ld.append(json.loads(self.script_body))
            else:
                require(not self.script_body.strip(), 'Inline executable script body')

    def handle_pi(self, data):
        raise ValueError('Processing instructions are not allowed')

    def handle_decl(self, decl):
        require(self.svg_buffer is None and decl.lower() == 'doctype html', 'Unapproved declaration')

    def unknown_decl(self, data):
        raise ValueError('Unapproved declaration')

    def handle_data(self, data):
        if self.svg_buffer is not None:
            self.svg_buffer += data
        elif self.in_script:
            self.script_body += data


def audit_svg(path):
    text = path.read_text(encoding='utf-8')
    if path.name == 'hero-animated.svg' and path.parent.name == 'assets':
        # Profile-only CSS exception. Remaining SVG uses the existing static parser.
        from art import HERO_ORBIT_CSS
        require(text.count('<style>') == 1 and text.count('</style>') == 1,
                'Unexpected animated profile stylesheet')
        match = re.search(r'<style>(.*?)</style>', text, re.S)
        require(match is not None and match.group(1) == HERO_ORBIT_CSS,
                'Unreviewed animated profile CSS')
        require(not re.search(r'@import|@font-face|url\s*\(|https?:|data:|\\',
                              match.group(1), re.I), 'External or escaped CSS resource')
        root = audit_svg_text(text.replace(match.group(0), '', 1))
        ids = {node.attrib.get('id') for node in root.iter()}
        require({f'public-node-{i}' for i in range(1, 7)} <= ids,
                'Missing reviewed public project nodes')
        no_disclosure(text)
    else:
        audit_svg_text(text)
    return True


def audit_svg_text(text, *, site_hero=False):
    require(len(text.encode()) < 100_000, 'SVG exceeds byte budget')
    require(not re.search(r'<\?|<!DOCTYPE|<!ENTITY', text, re.I), 'SVG processing instruction or entity declaration')
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError('Malformed SVG') from exc
    require(root.tag == '{http://www.w3.org/2000/svg}svg' and 'viewBox' in root.attrib, 'Invalid SVG root')
    ns = {'s': 'http://www.w3.org/2000/svg'}
    require(root.find('s:title', ns) is not None and root.find('s:desc', ns) is not None, 'SVG missing title/description')
    ids = {node.attrib['id'] for node in root.iter() if 'id' in node.attrib}
    require(len(ids) == sum('id' in node.attrib for node in root.iter()), 'Duplicate SVG id')
    allowed = {'svg', 'title', 'desc', 'defs', 'linearGradient', 'radialGradient', 'stop', 'path', 'rect', 'circle', 'ellipse', 'g', 'text'}
    attributes = {'id', 'viewBox', 'role', 'aria-labelledby', 'x1', 'y1', 'x2', 'y2', 'offset', 'stop-color', 'stop-opacity', 'cx', 'cy', 'r', 'fill', 'stroke', 'stroke-width', 'opacity', 'stroke-dasharray', 'rx', 'ry', 'x', 'y', 'width', 'height', 'transform', 'd', 'font-family', 'font-size', 'font-weight', 'text-anchor'}
    links = []
    for node in root.iter():
        tag = node.tag.rsplit('}', 1)[-1]
        require(node.tag.startswith('{http://www.w3.org/2000/svg}') and (tag in allowed or site_hero and tag == 'a'), 'Non-static SVG element')
        if tag == 'a':
            ident = node.attrib.get('id')
            require(site_hero and ident in set(ORBITAL_INTERNAL_LINKS) | {'orbital-ai-link'}, 'Unapproved SVG link')
            if ident == 'orbital-ai-link':
                require(set(node.attrib) == {'id', 'href', 'target', 'rel', 'tabindex', 'aria-label'}, 'Unapproved SVG link attributes')
                require(is_ask_ai_url(node.attrib['href']), 'Unreviewed ChatGPT prompt URL')
                require(node.attrib['target'] == '_blank' and node.attrib['rel'] == 'noopener noreferrer', 'Unsafe SVG link handling')
                require(node.attrib['aria-label'] == 'Ask ChatGPT about Jenya using public sources', 'Unreviewed SVG link label')
            else:
                require(set(node.attrib) == {'id', 'href', 'tabindex', 'aria-label'}, 'Unapproved SVG navigation attributes')
                require((node.attrib['href'], node.attrib['aria-label']) == ORBITAL_INTERNAL_LINKS[ident], 'Unapproved SVG navigation target')
            require(node.attrib['tabindex'] == '0', 'Inaccessible SVG link')
            links.append(ident)
        for name, value in node.attrib.items():
            require(name in (attributes | ({'href', 'target', 'rel', 'tabindex', 'aria-label'} if tag == 'a' else set())), 'SVG unsupported attribute')
            if name == 'href' and tag == 'a':
                continue  # Exact ChatGPT URL is already independently pinned.
            require(not re.search(r'https?:|data:|javascript:|@font-face', value), 'SVG external resource')
            if name == 'text-anchor':
                require(tag == 'text' and value in ('start', 'middle', 'end'), 'Unsupported SVG text anchor')
            if name in ('fill', 'stroke', 'stop-color'):
                require(re.fullmatch(r'#[0-9a-fA-F]{3,8}|none|currentColor|url\(#[A-Za-z][\w-]*\)', value), 'Unsupported SVG paint value')
            for ref in re.findall(r'url\s*\(([^)]+)\)', value, re.I):
                require(ref.startswith('#') and ref[1:] in ids, 'SVG unresolved paint reference')
    for node in root.iter():
        if 'aria-labelledby' in node.attrib:
            require(all(ref in ids for ref in node.attrib['aria-labelledby'].split()), 'SVG unresolved label reference')
    expected_links = set(ORBITAL_INTERNAL_LINKS) | {'orbital-ai-link'} if site_hero else set()
    require(len(links) == len(expected_links) and set(links) == expected_links, 'Missing or extra SVG link')
    if site_hero:
        require(root.attrib.get('role') == 'group', 'Inline SVG link is hidden from assistive technology')
    return root


def no_disclosure(text):
    for bad in ('Vast-CX-Suit', 'Control Plane', 'self-media-registry', 'self-offer-registry', 'self-revenue-registry', 'BEGIN PRIVATE KEY', 'ghp_', 'github_pat_', 'sk-proj-', '.svc.cluster.local'):
        require(bad.lower() not in text.lower(), f'Forbidden publication token: {bad}')
    require(not re.search(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', text), 'Unreviewed contact data')
    require(not re.search(r'\b(?:10\.(?:\d{1,3}\.){2}\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b', text), 'Private network address')


def audit_site(root):
    root = root.resolve()
    info = json.loads((root / 'build-info.json').read_text())
    require(isinstance(info, dict) and set(info) == {'schema_version', 'publication_state', 'manifest_sha256', 'generator_sha256', 'files'}, 'Invalid export metadata fields')
    require(info['schema_version'] == 'portfolio-export.v1', 'Unknown export')
    require(info['publication_state'] in ('DRAFT', 'RELEASE_APPROVED'), 'Unreviewed publication state')
    for key in ('manifest_sha256', 'generator_sha256'):
        require(isinstance(info[key], str) and re.fullmatch('[0-9a-f]{64}', info[key]), 'Invalid export digest: ' + key)
    files = info['files']
    require(isinstance(files, dict) and set(files) == EXPORT_FILES, 'Invalid export inventory')
    engineering = {'build-info.json', 'README.md', '.gitignore', 'scripts/audit.py', '.github/workflows/validate.yml'}
    actual = {str(p.relative_to(root)) for p in root.rglob('*') if p.is_file() and '.git' not in p.relative_to(root).parts and '__pycache__' not in p.relative_to(root).parts}
    require(not actual - set(files) - engineering, 'Unexpected file in publication export')
    for name, expected in files.items():
        require(isinstance(expected, str) and re.fullmatch('[0-9a-f]{64}', expected), 'Invalid file digest')
        path = (root / name).resolve()
        require(path.is_relative_to(root) and path.is_file(), f'Missing or unsafe export path: {name}')
        require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, f'Export digest drift: {name}')
        no_disclosure(path.read_text(encoding='utf-8'))
    page = Page()
    page.feed((root / 'index.html').read_text())
    require(not page.stack and page.svg_buffer is None, 'Unclosed HTML elements')
    require(len(page.inline_svgs) == 1 and page.local_scripts == 1, 'Missing orbital enhancement/fallback')
    require(hashlib.sha256((root / 'assets/orbital.js').read_bytes()).hexdigest() == ORBITAL_JS_SHA256, 'Unreviewed orbital script bytes')
    require(page.lang == 'en' and page.viewport == 'width=device-width, initial-scale=1', 'Language/viewport missing')
    require(page.headings.count('h1') == 1 and 'main' in page.ids, 'Missing main heading/landmark')
    require(page.canonical == SITE, 'Wrong canonical')
    require(page.json_ld == [json.loads((root / 'structured-data.json').read_text())], 'JSON-LD drift')
    indexing = info['publication_state'] == 'RELEASE_APPROVED'
    require(page.robots == ('index, follow' if indexing else 'noindex, nofollow'), 'Incorrect indexing meta')
    require(('Allow: /' if indexing else 'Disallow: /') in (root / 'robots.txt').read_text(), 'Incorrect robots rule')
    tree = ET.parse(root / 'sitemap.xml')
    require([x.text for x in tree.findall('.//{http://www.sitemaps.org/schemas/sitemap/0.9}loc')] == [SITE], 'Incorrect sitemap')
    for ref in page.refs:
        u = urlsplit(ref)
        require(u.scheme not in ('javascript', 'data', 'mailto'), 'Unapproved link protocol')
        if u.scheme or u.netloc:
            require(public_url(ref), f'URL outside public allowlist: {ref}')
        elif u.path:
            require(not u.query, 'Unexpected resource query')
            dest = (root / unquote(u.path)).resolve()
            require(dest.is_relative_to(root) and dest.is_file(), f'Missing or unsafe local resource: {ref}')
        else:
            require(u.fragment in page.ids, f'Broken local navigation: {ref}')
    svgs = list((root / 'assets').glob('*.svg'))
    for svg in svgs:
        audit_svg(svg)
    css = (root / 'styles.css').read_text()
    # This generated sheet needs neither escapes nor image/font resources. Refuse
    # them rather than trying to implement the browser's CSS tokenizer in regex.
    require('\\' not in css and not re.search(r'@import|url\s*\(|image-set\s*\(|src\s*\(|https?:|//|data:', css, re.I), 'External or escaped CSS resource')
    require('@media' in css and 'prefers-reduced-motion' in css and ':focus-visible' in css, 'Missing responsive/accessibility styles')
    return {'result': 'PASS', 'files_hashed': len(files), 'html_refs': len(page.refs), 'svg_checked': len(svgs), 'publication_state': info['publication_state']}


def audit_profile(root):
    text = (root / 'README.md').read_text()
    no_disclosure(text)
    urls = re.findall(r'https?://[^\s)"<>]+', text)
    require(all(public_url(url) for url in urls), 'README URL outside allowlist')
    for name in re.findall(r'\]\((assets/[^)]+|site/[^)]+)\)', text):
        require((root / name).is_file(), 'Broken README resource')
    for name in re.findall(r'(?:src|srcset)="(assets/[^"]+)"', text):
        require((root / name).is_file(), 'Broken README picture resource')
    for svg in (root / 'assets').glob('*.svg'):
        audit_svg(svg)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--site-only', action='store_true')
    args = parser.parse_args()
    try:
        if not args.site_only:
            audit_profile(args.root)
        print(json.dumps(audit_site(args.root if args.site_only else args.root / 'site'), sort_keys=True))
    except (ValueError, OSError, ET.ParseError) as exc:
        print(f'Audit failed: {exc}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
