#!/usr/bin/env python3
"""Offline static, navigation, SVG and accidental disclosure checks for a site export."""
import argparse
import hashlib
from html.parser import HTMLParser
from html import escape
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
STUDY_PAGE = 'orbital-study.html'
STUDY_CSS = 'orbital-study.css'
EXPORT_FILES = {STUDY_PAGE, STUDY_CSS, 'index.html', 'styles.css', 'robots.txt', 'sitemap.xml', 'llms.txt', 'structured-data.json', '.nojekyll', 'assets/favicon.svg', 'assets/orbital.svg', 'assets/orbital.js', 'assets/art-k8s.svg', 'assets/art-infra.svg', 'assets/art-fastapi.svg'}

# Pin the operator-approved Google Search Console public proof independently of export metadata.
GOOGLE_SITE_VERIFICATION_SHA256 = 'a6475c85fe4bae66692cff10cddff6369e8325752b3254d4cb654a0bf203161b'

# Pin reviewed executable bytes independently of the editable export manifest.
ORBITAL_JS_SHA256 = 'd8408178cd8a4586686d9effe1347b55bb3ed81a61da97f5555bee0709cf11b9'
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

# The one external script: the VAST CX support chat on the main page. The key is public;
# the widget server accepts it only from the site origins registered for it.
CHAT_WIDGET_KEY = 'wk_z-qex7p7Pgj5gGlG9cOuDHBa9R1F_oEn'
CHAT_WIDGET_ATTRS = {'async': None,
                     'src': 'https://app.vastcx.com/support/widget.v1.js#key=' + CHAT_WIDGET_KEY,
                     'data-vastcx-widget-key': CHAT_WIDGET_KEY}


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
    def __init__(self, *, study=False):
        super().__init__(convert_charrefs=True)
        self.study = study
        self.ids, self.refs, self.stack, self.headings = set(), [], [], []
        self.json_ld, self.in_script, self.script_body = [], False, ''
        self.canonical, self.robots, self.lang, self.viewport = None, None, None, None
        self.google_site_verification = False
        self.svg_buffer, self.inline_svgs = None, []
        self.inline_projects, self.inline_heroes = set(), 0
        self.context = []
        self.local_scripts, self.script_kind = 0, None
        self.chat_widgets = 0

    def handle_starttag(self, tag, attrs):
        if tag == 'svg' or self.svg_buffer is not None:
            if self.svg_buffer is None:
                self.svg_buffer = ''
            self.svg_buffer += self.get_starttag_text()
            return
        require(len(attrs) == len(dict(attrs)), 'Duplicate HTML attribute')
        attrs = dict(attrs)
        if tag == 'script' and attrs == CHAT_WIDGET_ATTRS:
            require(not self.study and self.stack == ['html', 'body'] and not self.chat_widgets,
                    'Chat widget belongs once in the main page body')
            self.chat_widgets += 1
            self.stack.append(tag)
            self.context.append(attrs)
            self.in_script, self.script_kind, self.script_body = True, 'widget', ''
            return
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
            self.context.append(attrs)
        if tag == 'html':
            self.lang = attrs.get('lang')
        if tag in {'h1', 'h2', 'h3'}:
            self.headings.append(tag)
        if tag == 'meta' and (attrs.get('name') or '').strip().lower() == 'google-site-verification':
            require(not self.study and self.stack == ['html', 'head'],
                    'Google verification belongs only in the main page head')
            require(not self.google_site_verification, 'Duplicate Google verification tag')
            require(set(attrs) == {'name', 'content'} and attrs['name'] == 'google-site-verification'
                    and hashlib.sha256((attrs['content'] or '').encode('utf-8')).hexdigest()
                    == GOOGLE_SITE_VERIFICATION_SHA256, 'Unreviewed Google verification tag')
            self.google_site_verification = True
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
                match = re.match(r'<svg id="project-(k8s|infra|fastapi)-art" ', self.svg_buffer)
                if match:
                    require(not self.study, 'Project artwork is not allowed in the historical study')
                    kind = match[1]
                    require(kind not in self.inline_projects, 'Duplicate inline project artwork')
                    require(self.stack[-2:] == ['article', 'div']
                            and self.context[-2].get('id') == kind
                            and self.context[-1].get('class') == 'project-art',
                            'Misplaced inline project artwork')
                    svg = audit_svg_text(self.svg_buffer)
                    prefix = f'project-{kind}-'
                    require(svg.attrib.get('id') == prefix + 'art'
                            and svg.attrib.get('role') == 'img'
                            and svg.attrib.get('viewBox') == '0 45 600 540'
                            and svg.attrib.get('aria-labelledby') == prefix + 'title ' + prefix + 'desc',
                            'Unexpected inline project SVG identity')
                    require(all(n.attrib['id'].startswith(prefix) for n in svg.iter() if 'id' in n.attrib),
                            'Foreign inline project SVG id')
                    ns = '{http://www.w3.org/2000/svg}'
                    require(svg.find(ns + 'title').attrib.get('id') == prefix + 'title'
                            and svg.find(ns + 'desc').attrib.get('id') == prefix + 'desc',
                            'Unexpected project SVG labels')
                    self.inline_projects.add(kind)
                else:
                    require(self.inline_heroes == 0, 'Unknown or duplicate inline SVG')
                    svg = audit_svg_text(self.svg_buffer, site_hero=True, study=self.study)
                    require(svg.attrib.get('aria-labelledby') == 'orbital-title orbital-desc',
                            'Unknown inline hero SVG identity')
                    self.inline_heroes += 1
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
        self.context.pop()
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
            self.svg_buffer += escape(data, quote=False)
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


def audit_svg_text(text, *, site_hero=False, study=False):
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
                target, label = ORBITAL_INTERNAL_LINKS[ident]
                if study:
                    target = 'index.html' + target
                require((node.attrib['href'], node.attrib['aria-label']) == (target, label), 'Unapproved SVG navigation target')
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


def audit_orbital_study(root, main):
    page = Page(study=True)
    page.feed((root / STUDY_PAGE).read_text(encoding='utf-8'))
    require(not page.stack and page.svg_buffer is None, 'Unclosed study HTML elements')
    require(len(page.inline_svgs) == 1 and page.inline_heroes == 1
            and not page.inline_projects and page.local_scripts == 1,
            'Invalid historical study projection')
    require(page.lang == 'en' and page.viewport == 'width=device-width, initial-scale=1',
            'Study language/viewport missing')
    require(page.headings.count('h1') == 1 and 'main' in page.ids, 'Missing study heading/landmark')
    require(page.canonical == SITE + STUDY_PAGE and page.robots == 'noindex, nofollow'
            and not page.json_ld, 'Historical study must not alter indexed portfolio metadata')
    required = {'#main', 'index.html', 'index.html#work', STUDY_CSS,
                'assets/favicon.svg', 'assets/orbital.js', PROFILE, SITE + STUDY_PAGE}
    required.update('index.html' + target for target, _ in ORBITAL_INTERNAL_LINKS.values())
    require(set(ref for ref in page.refs if not is_ask_ai_url(ref)) == required
            and sum(is_ask_ai_url(ref) for ref in page.refs) == 2,
            'Unexpected or missing historical study navigation/resources')
    for ref in required:
        u = urlsplit(ref)
        if u.scheme or u.netloc:
            require(ref in (PROFILE, SITE + STUDY_PAGE), 'Unexpected study external URL')
        elif u.path:
            dest = (root / u.path).resolve()
            require(dest.is_relative_to(root) and dest.is_file(), 'Missing study resource: ' + ref)
            if u.fragment:
                require(u.path == 'index.html' and u.fragment in main.ids,
                        'Broken study to profile navigation: ' + ref)
        else:
            require(u.fragment in page.ids, 'Broken study navigation: ' + ref)
    require(STUDY_PAGE in main.refs, 'Missing profile link to historical study')
    return len(page.refs)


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
    require(len(page.inline_svgs) == 4 and page.inline_heroes == 1
            and page.inline_projects == {'k8s', 'infra', 'fastapi'}
            and page.local_scripts == 1, 'Missing orbital or project enhancement/fallback')
    require(page.chat_widgets == 1, 'Missing chat widget')
    require(hashlib.sha256((root / 'assets/orbital.js').read_bytes()).hexdigest() == ORBITAL_JS_SHA256, 'Unreviewed orbital script bytes')
    require(page.lang == 'en' and page.viewport == 'width=device-width, initial-scale=1', 'Language/viewport missing')
    require(page.headings.count('h1') == 1 and 'main' in page.ids, 'Missing main heading/landmark')
    require(page.canonical == SITE, 'Wrong canonical')
    require(page.json_ld == [json.loads((root / 'structured-data.json').read_text())], 'JSON-LD drift')
    indexing = info['publication_state'] == 'RELEASE_APPROVED'
    require(page.google_site_verification == indexing, 'Incorrect Google verification publication state')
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
    study_refs = audit_orbital_study(root, page)
    svgs = list((root / 'assets').glob('*.svg'))
    for svg in svgs:
        audit_svg(svg)
    for name in ('styles.css', STUDY_CSS):
        css = (root / name).read_text(encoding='utf-8')
        # This generated sheet needs neither escapes nor image/font resources. Refuse
        # them rather than trying to implement the browser's CSS tokenizer in regex.
        require('\\' not in css and not re.search(r'@import|url\s*\(|image-set\s*\(|src\s*\(|https?:|//|data:', css, re.I), 'External or escaped CSS resource')
        require('@media' in css and 'prefers-reduced-motion' in css and ':focus-visible' in css, 'Missing responsive/accessibility styles')
    return {'result': 'PASS', 'files_hashed': len(files), 'html_refs': len(page.refs) + study_refs, 'svg_checked': len(svgs), 'publication_state': info['publication_state']}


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
