#!/usr/bin/env python3
"""Render a public website in isolated GitHub Actions Chromium and capture evidence.

This runner is deliberately read-only: no login, forms, clicks, downloads, or uploads
are performed against the audited website. Website JavaScript is enabled because
rendered visual appearance may depend on it. The run is short-lived and isolated.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import re
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from playwright.async_api import async_playwright, TimeoutError as PlaywrightTimeoutError

MAX_URL_CHARS = 2048
MAX_PAGE_HEIGHT = 12000
NAV_TIMEOUT_MS = 35000
SETTLE_MS = 1800
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".test", ".invalid", ".example")


def validate_public_url(raw: str) -> str:
    value = (raw or "").strip()
    if not value or len(value) > MAX_URL_CHARS:
        raise ValueError("Provide a valid public website URL (maximum 2048 characters).")
    if not re.match(r"^https?://", value, flags=re.I):
        value = "https://" + value
    parts = urlsplit(value)
    if parts.scheme.lower() not in {"http", "https"}:
        raise ValueError("Only HTTP and HTTPS URLs are supported.")
    if not parts.hostname or parts.username or parts.password:
        raise ValueError("The URL must have a hostname and must not contain embedded credentials.")
    try:
        port = parts.port
    except ValueError:
        raise ValueError("The URL contains an invalid port.") from None
    if port is not None and port not in {80, 443}:
        raise ValueError("Only standard public web ports 80 and 443 are allowed.")

    host = parts.hostname.encode("idna").decode("ascii").lower().rstrip(".")
    if not host or host == "localhost" or any(host.endswith(s) for s in BLOCKED_SUFFIXES):
        raise ValueError("Local and reserved hostnames are not allowed.")
    try:
        literal = ipaddress.ip_address(host)
        addresses = [literal]
    except ValueError:
        try:
            records = socket.getaddrinfo(host, port or (443 if parts.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
            addresses = [ipaddress.ip_address(record[4][0]) for record in records]
        except (OSError, ValueError):
            raise ValueError("The hostname could not be resolved.") from None
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("The hostname resolves to a private or non-public network address.")

    # Drop fragments; retain query parameters because public sites sometimes need them.
    netloc = f"[{host}]" if ":" in host else host
    if port and not ((parts.scheme.lower() == "http" and port == 80) or (parts.scheme.lower() == "https" and port == 443)):
        netloc = f"{netloc}:{port}"
    return urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))


def safe_request_url(url: str) -> bool:
    """Block private/local destinations for every browser subrequest and redirect."""
    try:
        validate_public_url(url)
        return True
    except Exception:
        return False


def display_url(url: str) -> str:
    """Avoid publishing query strings/fragments that may contain sensitive values."""
    try:
        parts = urlsplit(url)
        return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))
    except Exception:
        return "<URL unavailable>"


async def collect_page_evidence(page) -> dict:
    return await page.evaluate("""() => {
      const count = (sel) => document.querySelectorAll(sel).length;
      const text = (el) => (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 180);
      const headings = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5,h6')).slice(0, 40).map(el => ({
        level: Number(el.tagName.slice(1)), text: text(el)
      }));
      const links = Array.from(document.querySelectorAll('a[href]'));
      const sameOrigin = links.filter(a => { try { return new URL(a.href).origin === location.origin; } catch { return false; } }).length;
      const images = Array.from(document.images).slice(0, 80).map(img => ({
        alt: img.getAttribute('alt'), hasAlt: img.hasAttribute('alt'), src: (() => { try { const u = new URL(img.currentSrc || img.src || '', location.href); return u.origin + u.pathname; } catch { return ''; } })()
      }));
      const style = getComputedStyle(document.body || document.documentElement);
      const rootStyle = getComputedStyle(document.documentElement);
      const rect = document.documentElement.getBoundingClientRect();
      const controls = Array.from(document.querySelectorAll('input,select,textarea,button')).slice(0, 80).map(el => ({
        tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '',
        text: text(el), ariaLabel: el.getAttribute('aria-label') || '',
        ariaLabelledby: el.getAttribute('aria-labelledby') || '',
        id: el.id || '', hasAssociatedLabel: !!(el.labels && el.labels.length)
      }));
      return {
        title: document.title || '', url: location.href,
        metaDescription: document.querySelector('meta[name="description"]')?.content || '',
        viewportMeta: document.querySelector('meta[name="viewport"]')?.content || '',
        counts: {
          header: count('header'), nav: count('nav'), main: count('main'), section: count('section'),
          article: count('article'), footer: count('footer'), h1: count('h1'), h2: count('h2'), h3: count('h3'),
          links: links.length, internalLinks: sameOrigin, externalLinks: links.length - sameOrigin,
          buttons: count('button'), forms: count('form'), images: count('img'), videos: count('video'),
          svg: count('svg'), scripts: count('script'), stylesheets: count('link[rel~="stylesheet"]')
        },
        headings, images,
        missingImageAltCount: images.filter(i => !i.hasAlt || !i.alt.trim()).length,
        controls,
        document: { width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight,
                    bodyWidth: document.body?.scrollWidth || 0, bodyHeight: document.body?.scrollHeight || 0 },
        bodyStyle: { color: style.color, backgroundColor: style.backgroundColor,
                     fontFamily: style.fontFamily, fontSize: style.fontSize, lineHeight: style.lineHeight },
        rootBackground: rootStyle.backgroundColor,
        viewport: { width: innerWidth, height: innerHeight, devicePixelRatio },
        reducedMotion: matchMedia('(prefers-reduced-motion: reduce)').matches
      };
    }""")


async def main() -> int:
    raw_url = os.environ.get("AUDIT_URL", "")
    audit_id = re.sub(r"[^A-Za-z0-9_-]", "", os.environ.get("AUDIT_ID", "audit"))[:48] or "audit"
    output_dir = Path(os.environ.get("OUTPUT_DIR", "visual-output"))
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "report.json"
    markdown_path = output_dir / "report.md"

    try:
        url = validate_public_url(raw_url)
    except ValueError as exc:
        error = {"status": "rejected", "error": str(exc), "audit_id": audit_id}
        report_path.write_text(json.dumps(error, indent=2), encoding="utf-8")
        markdown_path.write_text(f"# Thor Visual Audit\n\n**Rejected:** {exc}\n", encoding="utf-8")
        print(str(exc), file=sys.stderr)
        return 2

    results = {
        "audit_id": audit_id,
        "requested_url": display_url(url),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "method": "Isolated Chromium render; public HTTP(S) only; no login, form submission, clicking, or downloads.",
        "limitations": [
            "Website JavaScript runs in the isolated browser to render the page.",
            "No login, credentials, form submission, purchasing, or website changes are performed.",
            "Only the initial page is inspected; links are counted but not opened.",
            "Screenshots show a rendered state, not proof that every interaction works.",
            "DNS/IP checks are defense-in-depth and do not pin an IP to the browser connection."
        ],
        "views": {}
    }

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            for name, viewport in (("desktop", {"width": 1440, "height": 1000}),
                                   ("mobile", {"width": 390, "height": 844})):
                context = await browser.new_context(viewport=viewport, device_scale_factor=1,
                                                    is_mobile=(name == "mobile"),
                                                    has_touch=(name == "mobile"),
                                                    accept_downloads=False,
                                                    service_workers="block")
                page = await context.new_page()
                page.set_default_navigation_timeout(NAV_TIMEOUT_MS)
                page.set_default_timeout(10000)

                async def guard(route):
                    request_url = route.request.url
                    if route.request.method in {"GET", "HEAD"} and safe_request_url(request_url):
                        await route.continue_()
                    else:
                        await route.abort("blockedbyclient")

                await page.route("**/*", guard)
                page.on("popup", lambda popup: asyncio.create_task(popup.close()))
                try:
                    response = await page.goto(url, wait_until="domcontentloaded")
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8000)
                    except PlaywrightTimeoutError:
                        pass
                    await page.wait_for_timeout(SETTLE_MS)
                    evidence = await collect_page_evidence(page)
                    evidence["httpStatus"] = response.status if response else None
                    evidence["finalUrl"] = display_url(page.url)
                    evidence["screenshotMode"] = "full_page" if evidence["document"]["height"] <= MAX_PAGE_HEIGHT else "viewport_only_height_limited"
                    screenshot_path = output_dir / f"{name}.png"
                    await page.screenshot(path=str(screenshot_path), full_page=(evidence["document"]["height"] <= MAX_PAGE_HEIGHT),
                                          animations="disabled", timeout=20000)
                    results["views"][name] = evidence
                    print(f"{name} capture complete: HTTP {evidence['httpStatus']}")
                except Exception as exc:
                    results["views"][name] = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
                    print(f"{name} capture failed: {type(exc).__name__}", file=sys.stderr)
                finally:
                    await context.close()
        finally:
            await browser.close()

    report_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Thor Visual Website Audit", "",
        f"- Audit ID: `{audit_id}`", f"- Requested URL: {display_url(url)}",
        f"- UTC time: {results['created_at_utc']}", "",
        "> This is a rendered visual inspection of a public page. It does not certify accessibility or prove interactions work.", ""
    ]
    for name, evidence in results["views"].items():
        lines += [f"## {name.title()} view", ""]
        if "error" in evidence:
            lines += [f"Capture error: `{evidence['error']}`", ""]
            continue
        lines += [
            f"- HTTP status: {evidence.get('httpStatus')}",
            f"- Final URL: {display_url(evidence.get('finalUrl', ''))}",
            f"- Page title: {evidence.get('title') or '(not found)'}",
            f"- Viewport: {evidence['viewport']['width']} × {evidence['viewport']['height']}",
            f"- Document size: {evidence['document']['width']} × {evidence['document']['height']}",
            f"- Links: {evidence['counts']['links']} total ({evidence['counts']['internalLinks']} internal, {evidence['counts']['externalLinks']} external)",
            f"- Headings: H1={evidence['counts']['h1']}, H2={evidence['counts']['h2']}, H3={evidence['counts']['h3']}",
            f"- Images: {evidence['counts']['images']} total; missing/empty alt: {evidence['missingImageAltCount']}",
            f"- Body font: {evidence['bodyStyle']['fontFamily']} at {evidence['bodyStyle']['fontSize']}",
            f"- Body colors: text `{evidence['bodyStyle']['color']}`, background `{evidence['bodyStyle']['backgroundColor']}`",
            f"- Screenshot: `{name}.png` ({evidence['screenshotMode']})", ""
        ]
    lines += ["## Safety and limitations", ""] + [f"- {item}" for item in results["limitations"]]
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if not any("error" not in view for view in results["views"].values()):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
