"""Batch PDF page: one tab per balance (?b=left / ?b=centre) listing the batches in its
press log, makes the weight-of-tablets PDF.

Started by run.py (live-balance-start.bat); on its own: python app/web.py, then open http://localhost:8086/
Its own process (standard library web server), independent of the recorder. Other PCs and
phones on the network can open http://<this-pc>:8086/ too. Shows the recorder's live
picture and status (data/live/<balance>/) in its Live panel.

Every PDF made is remembered in data/reports/prints.json (balance, cycles, start position,
where the sheet ended, product), so the page can pre-tick the cycles not yet in a PDF and
suggest the position to continue a part-printed sheet at.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import importlib
import json
import logging
import os
import re
import socket
import threading
import time
from datetime import datetime, timedelta

if hasattr(time, "tzset"):
    os.environ.setdefault("TZ", "Asia/Kolkata")
    time.tzset()
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

from dotenv import dotenv_values

import balance
import report

ROOT = Path(__file__).resolve().parents[1]  # project folder (this file is in app/)
HOST, PORT = "0.0.0.0", 8086   # 127.0.0.1 = this PC only
REPORT_DIR = ROOT / "data" / "reports"
PRINTS_JSON = "prints.json"    # in REPORT_DIR
IN_PROGRESS_SEC = 600          # an unfinished cycle pressed this recently is still being weighed
_RAW_PRODUCT_LIST = (dotenv_values(ROOT / ".env").get("LB_PRODUCT_LIST")
                     or os.getenv("LB_PRODUCT_LIST")
                     or "//192.168.29.250/f/BATCHDTL/BATCHDTL.csv")
PRODUCT_LIST = Path(_RAW_PRODUCT_LIST.replace("\\", "/"))  # batch number -> product name, on another PC
PRODUCT_EVERY_SEC = 60
ADMIN_KEY = (dotenv_values(ROOT / ".env").get("LB_ADMIN_KEY") or os.getenv("LB_ADMIN_KEY") or "").strip()
ADMIN_PATH = (dotenv_values(ROOT / ".env").get("LB_ADMIN_PATH") or os.getenv("LB_ADMIN_PATH") or "").strip()
ADMIN_COOKIE = "lb_adm"

log = logging.getLogger("web")


def _admin_token() -> str:
    return hmac.new(ADMIN_KEY.encode(), b"live-balance-admin", hashlib.sha256).hexdigest()


def _admin_authed(handler: BaseHTTPRequestHandler) -> bool:
    if not ADMIN_KEY or not ADMIN_PATH:
        return False
    cookie = handler.headers.get("Cookie", "")
    m = re.search(r"(?:^|;\s*)" + re.escape(ADMIN_COOKIE) + r"=([^;]+)", cookie)
    return bool(m and hmac.compare_digest(m.group(1), _admin_token()))


def _admin_key_ok(key: str) -> bool:
    return bool(ADMIN_KEY and key and hmac.compare_digest(key, ADMIN_KEY))

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Batch Reports &mdash; Live Balance</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500;600;700&family=Fira+Sans:wght@300;400;500;600;700&display=swap" rel="stylesheet">
<style>
  /* ── Design Tokens ─────────────────────────────────────────────────────── */
  :root {
    /* Light palette – Industrial Slate (B2B/SaaS) */
    --bg:          #f8fafc;
    --bg-2:        #f1f5f9;
    --card:        #ffffff;
    --card-2:      #f8fafc;
    --ink:         #0f172a;
    --ink-2:       #334155;
    --muted:       #64748b;
    --line:        #e2e8f0;
    --line-2:      #cbd5e1;
    --soft:        #f1f5f9;

    /* Accent – strong blue (operational CTA) */
    --accent:      #1d4ed8;
    --accent-h:    #1e40af;
    --accent-soft: #dbeafe;
    --accent-txt:  #1e3a8a;

    /* Status */
    --ok:          #15803d;
    --ok-soft:     #dcfce7;
    --ok-ring:     #86efac;
    --warn:        #b45309;
    --warn-soft:   #fef3c7;
    --warn-ring:   #fcd34d;
    --err:         #dc2626;
    --err-soft:    #fee2e2;
    --err-ring:    #fca5a5;

    /* Interactive */
    --focus:       #1d4ed8;
    --focus-ring:  rgba(29,78,216,.35);

    /* Typography */
    --font-sans:   'Fira Sans', system-ui, 'Segoe UI', sans-serif;
    --font-mono:   'Fira Code', ui-monospace, Consolas, monospace;

    /* Spacing & radii */
    --r-sm:  6px;
    --r-md:  10px;
    --r-lg:  14px;
    --r-xl:  18px;

    /* Shadows */
    --shadow-xs: 0 1px 2px rgba(15,23,42,.06);
    --shadow-sm: 0 1px 3px rgba(15,23,42,.08), 0 1px 2px rgba(15,23,42,.06);
    --shadow-md: 0 4px 6px rgba(15,23,42,.07), 0 2px 4px rgba(15,23,42,.05);
  }

  @media (prefers-color-scheme: dark) {
    :root {
      --bg:          #0f172a;
      --bg-2:        #1e293b;
      --card:        #1e293b;
      --card-2:      #0f172a;
      --ink:         #f8fafc;
      --ink-2:       #e2e8f0;
      --muted:       #94a3b8;
      --line:        #334155;
      --line-2:      #475569;
      --soft:        #1e293b;

      --accent:      #3b82f6;
      --accent-h:    #60a5fa;
      --accent-soft: #1e3a5f;
      --accent-txt:  #93c5fd;

      --ok:          #4ade80;
      --ok-soft:     #14532d;
      --ok-ring:     #166534;
      --warn:        #fbbf24;
      --warn-soft:   #451a03;
      --warn-ring:   #92400e;
      --err:         #f87171;
      --err-soft:    #450a0a;
      --err-ring:    #991b1b;

      --focus:       #3b82f6;
      --focus-ring:  rgba(59,130,246,.4);

      --shadow-xs: 0 1px 2px rgba(0,0,0,.3);
      --shadow-sm: 0 1px 3px rgba(0,0,0,.35), 0 1px 2px rgba(0,0,0,.3);
      --shadow-md: 0 4px 6px rgba(0,0,0,.3), 0 2px 4px rgba(0,0,0,.25);
    }
  }

  /* ── Base Reset ─────────────────────────────────────────────────────────── */
  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0 }
  html { -webkit-text-size-adjust: 100% }
  body {
    font-family: var(--font-sans);
    font-size: 15px;
    line-height: 1.5;
    background: var(--bg);
    color: var(--ink);
    min-height: 100vh;
  }
  :focus-visible {
    outline: 2px solid var(--focus);
    outline-offset: 2px;
    border-radius: var(--r-sm);
  }
  [hidden] { display: none !important }

  /* ── Layout Shell ───────────────────────────────────────────────────────── */
  .wrap { max-width: 1480px; margin: auto; padding: 0 20px 20px }

  @media (min-width: 900px) {
    .wrap { height: 100vh; display: flex; flex-direction: column }
    main { flex: 1; min-height: 0 }
  }

  main {
    display: grid;
    grid-template-columns: 320px minmax(0, 1fr);
    gap: 20px;
    margin-top: 20px;
    align-items: start;
  }

  @media (max-width: 899px) {
    main { grid-template-columns: 1fr }
  }

  .side { display: grid; gap: 16px }

  @media (min-width: 900px) {
    main { grid-template-rows: minmax(0, 1fr) }
    .side, .batches { height: 100%; overflow-y: auto }
    .batches { padding-right: 4px }
  }

  .batches { display: flex; flex-direction: column; gap: 12px; container-type: inline-size }
  .batches > * { flex: none }

  /* ── App Header ─────────────────────────────────────────────────────────── */
  .app-header {
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    align-items: center;
    justify-content: space-between;
    padding: 16px 0 14px;
    border-bottom: 1px solid var(--line);
  }

  .header-brand { display: flex; align-items: center; gap: 12px }

  .brand-icon {
    width: 36px; height: 36px;
    background: var(--accent);
    border-radius: var(--r-md);
    display: flex; align-items: center; justify-content: center;
    flex-shrink: 0;
    box-shadow: var(--shadow-sm);
  }
  .brand-icon svg { width: 20px; height: 20px; fill: none; stroke: #fff; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round }

  .brand-text h1 {
    font-size: 17px;
    font-weight: 700;
    letter-spacing: -.01em;
    line-height: 1.2;
    color: var(--ink);
  }
  .brand-text .sub {
    font-size: 12.5px;
    color: var(--muted);
    margin-top: 1px;
    font-family: var(--font-mono);
    letter-spacing: .01em;
  }

  .header-controls { display: flex; align-items: center; gap: 10px; flex-wrap: wrap }

  /* ── Tabs ───────────────────────────────────────────────────────────────── */
  .tabs-wrap { margin-top: 12px }

  .tabs {
    display: inline-flex;
    gap: 2px;
    padding: 3px;
    background: var(--bg-2);
    border: 1px solid var(--line);
    border-radius: var(--r-md);
    max-width: 100%;
  }

  .tabs a {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 14px;
    border-radius: var(--r-sm);
    color: var(--ink-2);
    text-decoration: none;
    font-weight: 600;
    font-size: 13.5px;
    white-space: nowrap;
    transition: background 150ms, color 150ms;
  }
  .tabs a small {
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 400;
    color: var(--muted);
    background: var(--line);
    padding: 1px 6px;
    border-radius: 999px;
  }
  .tabs a:hover { background: var(--card); color: var(--ink) }
  .tabs a[aria-current] {
    background: var(--accent);
    color: #fff;
    box-shadow: var(--shadow-sm);
  }
  .tabs a[aria-current] small { background: rgba(255,255,255,.2); color: rgba(255,255,255,.9) }

  @media (max-width: 520px) {
    .tabs { width: 100% }
    .tabs a { flex: 1; justify-content: center; padding: 6px 8px }
    .tabs a small { display: none }
  }

  /* ── LAN urls ───────────────────────────────────────────────────────────── */
  .lan { font-size: 12px; color: var(--muted) }
  .lan a { color: var(--accent); font-family: var(--font-mono); font-size: 11.5px }

  /* ── Search ─────────────────────────────────────────────────────────────── */
  .search-wrap { position: relative }
  .search-icon {
    position: absolute; left: 10px; top: 50%; transform: translateY(-50%);
    width: 16px; height: 16px; pointer-events: none; color: var(--muted);
  }
  .search {
    padding: 8px 12px 8px 34px;
    font-size: 14px;
    font-family: var(--font-sans);
    border: 1px solid var(--line);
    border-radius: var(--r-md);
    background: var(--card);
    color: var(--ink);
    width: 240px;
    transition: border-color 150ms, box-shadow 150ms;
    box-shadow: var(--shadow-xs);
  }
  .search::placeholder { color: var(--muted) }
  .search:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--focus-ring); outline: none }

  /* ── Banner ─────────────────────────────────────────────────────────────── */
  .banner {
    display: flex;
    align-items: center;
    gap: 10px;
    margin: 14px 0 0;
    padding: 11px 16px;
    border-radius: var(--r-md);
    border: 1px solid var(--err-ring);
    background: var(--err-soft);
    color: var(--err);
    font-weight: 600;
    font-size: 14px;
  }
  .banner.ok {
    border-color: var(--ok-ring);
    background: var(--ok-soft);
    color: var(--ok);
  }
  .banner-icon { flex-shrink: 0; width: 18px; height: 18px }

  /* ── Batch Cards ─────────────────────────────────────────────────────────── */
  details.batch {
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: var(--r-lg);
    overflow: clip;
    box-shadow: var(--shadow-xs);
    transition: border-color 150ms, box-shadow 150ms;
  }
  details.batch:hover { border-color: var(--line-2); box-shadow: var(--shadow-sm) }
  details.batch[open] { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent), var(--shadow-sm) }

  summary {
    list-style: none;
    cursor: pointer;
    padding: 14px 18px;
    display: flex;
    flex-wrap: wrap;
    gap: 6px 12px;
    align-items: center;
    user-select: none;
    transition: background 150ms;
  }
  summary:hover { background: var(--soft) }
  details[open] > summary { background: var(--soft) }
  summary::-webkit-details-marker { display: none }

  /* Chevron icon */
  summary::before {
    content: "";
    width: 7px; height: 7px;
    border-right: 2px solid var(--muted);
    border-bottom: 2px solid var(--muted);
    transform: rotate(-45deg);
    transition: transform 200ms cubic-bezier(.4,0,.2,1);
    margin-right: 4px;
    flex-shrink: 0;
  }
  details[open] > summary::before { transform: rotate(45deg) }

  .bno {
    font-family: var(--font-mono);
    font-size: 20px;
    font-weight: 700;
    letter-spacing: .05em;
    color: var(--ink);
    line-height: 1.2;
  }
  .meta { color: var(--muted); font-size: 12.5px; font-family: var(--font-mono) }
  .state { margin-left: auto; display: flex; align-items: center; gap: 6px }

  /* ── Status Chips ───────────────────────────────────────────────────────── */
  .chip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    font-family: var(--font-mono);
    white-space: nowrap;
    letter-spacing: .01em;
  }
  .chip::before {
    content: "";
    width: 6px; height: 6px;
    border-radius: 50%;
    flex-shrink: 0;
  }
  .chip.ok  { background: var(--ok-soft);   color: var(--ok);   border: 1px solid var(--ok-ring) }
  .chip.ok::before  { background: var(--ok) }
  .chip.bad { background: var(--err-soft);  color: var(--err);  border: 1px solid var(--err-ring) }
  .chip.bad::before { background: var(--err) }
  .chip.live {
    background: var(--accent-soft); color: var(--accent-txt); border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent);
    animation: pulse-border 2s ease-in-out infinite;
  }
  .chip.live::before { background: var(--accent); animation: pulse-dot 2s ease-in-out infinite }
  .chip.done { background: var(--soft); color: var(--muted); border: 1px solid var(--line) }
  .chip.done::before { background: var(--muted) }

  @keyframes pulse-dot {
    0%, 100% { opacity: 1 }
    50% { opacity: .3 }
  }
  @keyframes pulse-border {
    0%, 100% { box-shadow: none }
    50% { box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 20%, transparent) }
  }
  @media (prefers-reduced-motion: reduce) {
    .chip.live, .chip.live::before { animation: none }
  }

  /* ── Batch Body ─────────────────────────────────────────────────────────── */
  .body {
    display: grid;
    grid-template-columns: minmax(0, 1fr) 300px;
    border-top: 1px solid var(--line);
  }
  @container (min-width: 641px) { .panel { position: sticky; top: 0; align-self: start } }
  @container (max-width: 640px) {
    .body { grid-template-columns: 1fr }
    .panel { border-left: 0 !important; border-top: 1px solid var(--line) }
  }

  /* ── Cycle List ─────────────────────────────────────────────────────────── */
  .cycles { padding: 2px 0 }

  .picks {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 8px 18px 6px;
    font-size: 12.5px;
    color: var(--muted);
    flex-wrap: wrap;
  }
  .picks .pick-label { margin-right: 4px; font-weight: 500 }
  .picks button {
    background: none;
    border: 1px solid var(--line);
    padding: 2px 10px;
    border-radius: 999px;
    color: var(--ink-2);
    font: inherit;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    transition: background 120ms, border-color 120ms;
  }
  .picks button:hover { background: var(--accent-soft); border-color: var(--accent); color: var(--accent-txt) }
  .picks .sep { color: var(--line-2); padding: 0 2px }

  .cycle {
    padding: 11px 18px;
    border-top: 1px solid var(--soft);
    transition: background 120ms;
  }
  .cycle:first-child { border-top: none }
  .cycle:hover { background: var(--soft) }
  .cycle.locked:hover { background: none }

  .crow {
    display: grid;
    grid-template-columns: 20px 1fr auto;
    gap: 2px 10px;
    align-items: start;
    cursor: pointer;
  }
  .cycle.locked .crow { cursor: default }

  .crow input[type=checkbox] {
    width: 16px; height: 16px;
    margin: 3px 0 0;
    accent-color: var(--accent);
    cursor: pointer;
    border-radius: var(--r-sm);
  }

  .cname {
    font-weight: 600;
    font-size: 14px;
    color: var(--ink);
  }
  .ctime {
    color: var(--muted);
    font-size: 12.5px;
    font-family: var(--font-mono);
    margin-top: 1px;
  }
  .cside { text-align: right; display: grid; gap: 3px; justify-items: end }
  .inpdf {
    font-size: 11.5px;
    color: var(--muted);
    font-family: var(--font-mono);
  }

  .notes {
    margin: 6px 0 0 30px;
    padding: 0;
    list-style: none;
    display: grid;
    gap: 3px;
  }
  .notes li {
    display: flex;
    align-items: flex-start;
    gap: 6px;
    font-size: 12.5px;
    color: var(--warn);
    padding: 3px 8px;
    background: var(--warn-soft);
    border-radius: var(--r-sm);
    border-left: 2px solid var(--warn-ring);
  }
  .notes li::before { content: "\\26A0\\FE0E"; flex-shrink: 0 }

  .anyway {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin: 6px 0 0 30px;
    font-size: 12.5px;
    color: var(--warn);
    cursor: pointer;
    padding: 3px 8px;
    border-radius: var(--r-sm);
    border: 1px dashed var(--warn-ring);
    background: var(--warn-soft);
    transition: background 120ms;
  }
  .anyway:hover { background: var(--warn-ring) }
  .anyway input { width: 14px; height: 14px; margin: 0; accent-color: var(--warn) }

  .cact { margin: 5px 0 0 30px }
  .del {
    background: none;
    border: 0;
    padding: 2px 0;
    color: var(--muted);
    font: inherit;
    font-size: 12px;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    transition: color 120ms;
  }
  .del::before { content: "×"; font-size: 14px; font-weight: 700; line-height: 1 }
  .del:hover, .del:focus-visible { color: var(--err) }

  /* ── PDF Panel ──────────────────────────────────────────────────────────── */
  .panel {
    padding: 16px 18px;
    border-left: 1px solid var(--line);
    background: var(--bg-2);
    display: grid;
    gap: 14px;
    align-content: start;
  }

  .panel label.f {
    display: block;
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: .05em;
    margin-bottom: 5px;
  }
  .panel input[type=text] {
    width: 100%;
    padding: 8px 10px;
    font-size: 14px;
    font-family: var(--font-sans);
    border: 1px solid var(--line);
    border-radius: var(--r-md);
    background: var(--card);
    color: var(--ink);
    transition: border-color 150ms, box-shadow 150ms;
  }
  .panel input[type=text]:focus { border-color: var(--accent); box-shadow: 0 0 0 3px var(--focus-ring); outline: none }
  .panel input[readonly] { background: var(--soft); color: var(--muted); cursor: default }

  /* Segmented control */
  .seg-label {
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: .05em;
    margin-bottom: 5px;
  }
  .seg {
    display: flex;
    border: 1px solid var(--line);
    border-radius: var(--r-md);
    overflow: hidden;
    background: var(--card);
    box-shadow: var(--shadow-xs);
  }
  .seg label {
    position: relative;
    flex: 1;
    text-align: center;
    padding: 7px 0;
    cursor: pointer;
    font-weight: 600;
    font-family: var(--font-mono);
    font-size: 13px;
    border-left: 1px solid var(--line);
    color: var(--ink-2);
    transition: background 120ms, color 120ms;
  }
  .seg label:first-child { border-left: 0 }
  .seg input { position: absolute; opacity: 0; pointer-events: none }
  .seg label:has(input:checked) { background: var(--accent); color: #fff; border-color: var(--accent) }
  .seg label:hover:not(:has(input:checked)) { background: var(--soft) }
  .seg label:has(input:focus-visible) { outline: 2px solid var(--focus); outline-offset: -3px }

  .hint { font-size: 12px; color: var(--muted); margin-top: 4px; line-height: 1.4 }

  /* Sheet preview */
  .prev { display: flex; gap: 12px; align-items: flex-start }
  .sheet {
    position: relative;
    width: 88px; height: 124px;
    background: #fff;
    border: 1px solid var(--line-2);
    border-radius: 4px;
    box-shadow: var(--shadow-sm);
    flex: none;
  }
  .sheet .area { position: absolute; left: 14%; right: 14%; top: 10.1%; bottom: 6.7% }
  .sheet .blk {
    position: absolute; left: 0; right: 0;
    border-radius: 2px;
    font: 600 8px/1 var(--font-mono);
    display: flex; align-items: center; justify-content: center;
    overflow: hidden;
  }
  .sheet .old { background: repeating-linear-gradient(-45deg, #cbd5e1 0 3px, #e2e8f0 3px 6px); color: #64748b }
  .sheet .new { background: var(--accent); color: #fff }
  .plegend { font-size: 12px; color: var(--muted); display: grid; gap: 5px; line-height: 1.3 }
  .plegend b { color: var(--ink); font-weight: 600 }

  /* PDF action */
  .go {
    width: 100%;
    padding: 10px 16px;
    font-size: 14px;
    font-weight: 600;
    font-family: var(--font-sans);
    border-radius: var(--r-md);
    border: 0;
    background: var(--accent);
    color: #fff;
    cursor: pointer;
    transition: background 150ms, transform 100ms;
    box-shadow: var(--shadow-sm);
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
  }
  .go:hover:not(:disabled) { background: var(--accent-h); transform: translateY(-1px); box-shadow: var(--shadow-md) }
  .go:active:not(:disabled) { transform: translateY(0) }
  .go:disabled { background: var(--line); color: var(--muted); cursor: not-allowed; box-shadow: none }
  .tip { font-size: 11.5px; color: var(--muted); line-height: 1.4 }

  /* ── Live Panel ─────────────────────────────────────────────────────────── */
  .live {
    display: grid;
    gap: 14px;
    background: var(--card);
    border: 1px solid var(--line);
    border-radius: var(--r-lg);
    padding: 14px;
    box-shadow: var(--shadow-sm);
  }
  .live-title {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: .08em;
    color: var(--muted);
    margin-bottom: 2px;
  }
  .cam {
    display: block; width: 100%; height: auto;
    max-height: 50vh; object-fit: contain;
    border-radius: var(--r-md);
    background: var(--soft);
  }
  .camopen {
    position: relative; display: block; width: 100%;
    padding: 0; border: 0; background: none; cursor: zoom-in;
    border-radius: var(--r-md);
    transition: opacity 150ms;
  }
  .camopen:hover { opacity: .95 }
  .enlarge {
    position: absolute; right: 8px; bottom: 8px;
    display: flex; align-items: center; gap: 5px;
    padding: 4px 10px; border-radius: 999px;
    font-size: 11.5px; font-weight: 600;
    background: rgba(0,0,0,.65); color: #fff; opacity: .8;
    transition: opacity 150ms;
    backdrop-filter: blur(4px);
  }
  .camopen:hover .enlarge, .camopen:focus-visible .enlarge { opacity: 1 }

  /* Full-screen dialog */
  .camdlg {
    padding: 0; border: 0;
    background: #000;
    width: min(96vw, 1200px); height: 94vh; max-height: 94vh;
    border-radius: var(--r-xl); overflow: hidden;
  }
  .camdlg::backdrop { background: rgba(0,0,0,.8); backdrop-filter: blur(4px) }
  .stage { position: relative; width: 100%; height: 100%; display: flex; align-items: center; justify-content: center }
  .stage .big { max-width: 100%; max-height: 100%; object-fit: contain }

  .ov {
    position: absolute;
    display: grid; gap: 2px;
    padding: 10px 14px;
    border-radius: var(--r-md);
    background: rgba(0,0,0,.65);
    color: #fff;
    font-variant-numeric: tabular-nums;
    max-width: calc(50% - 24px);
    backdrop-filter: blur(8px);
    border: 1px solid rgba(255,255,255,.1);
  }
  .ov.tl { top: 12px; left: 12px }
  .ov.tr { top: 12px; right: 56px }
  .ov.bl { bottom: 12px; left: 12px }
  .ov.br { bottom: 12px; right: 12px; text-align: right }
  .ov .k { font-size: 10px; text-transform: uppercase; letter-spacing: .08em; opacity: .65; font-weight: 600 }
  .ov .v { font: 700 clamp(18px, 3vw, 28px)/1.15 var(--font-mono); letter-spacing: 1px }
  .ov .big-w { font-size: clamp(26px, 5vw, 48px) }
  .ov-press, .ov-switch, .ov-display { font-size: 13px }
  .ov-tab { font-size: clamp(14px, 2vw, 20px); margin-bottom: 4px }
  .ov-tab b { font-size: 1.3em; font-variant-numeric: tabular-nums }
  .ov .warn { color: #fbbf24 }
  .ov .bad  { color: #f87171 }
  .ov .good { color: #4ade80 }
  .ov-live {
    display: flex; align-items: center; gap: 7px;
    font-size: 12px; font-weight: 700; text-transform: uppercase; letter-spacing: .06em;
  }
  .ov-live::before {
    content: ""; width: 8px; height: 8px; border-radius: 50%;
    background: currentColor; flex-shrink: 0;
  }
  .ov-live.good::before { animation: pulse-dot 1.5s ease-in-out infinite }
  @media (prefers-reduced-motion: reduce) { .ov-live.good::before { animation: none } }

  .close {
    position: absolute; top: 10px; right: 10px;
    width: 36px; height: 36px; border-radius: 50%;
    border: 1px solid rgba(255,255,255,.2);
    font-size: 20px; line-height: 1;
    background: rgba(0,0,0,.65); color: #fff; cursor: pointer;
    display: flex; align-items: center; justify-content: center;
    transition: background 150ms;
    backdrop-filter: blur(8px);
  }
  .close:hover { background: rgba(220,38,38,.8) }

  @media (max-width: 600px) {
    .ov { padding: 6px 9px }
    .ov.tr { top: auto; bottom: 84px; right: 12px }
  }
  @media (max-width: 899px) { .live { grid-template-columns: minmax(0, 220px) 1fr } }
  @media (max-width: 520px) { .live { grid-template-columns: 1fr } .cam { max-width: 300px } }

  /* ── Health Checks ──────────────────────────────────────────────────────── */
  .health { min-width: 0 }
  .health h2 {
    font-size: 14px; font-weight: 700; margin-bottom: 10px;
    display: flex; align-items: center; gap: 8px;
  }
  .upd { font-size: 11px; color: var(--muted); font-weight: 400 }
  .checks { list-style: none; display: grid; gap: 5px; font-size: 13px }
  .checks li {
    display: flex; gap: 8px; align-items: flex-start;
    padding: 5px 8px; border-radius: var(--r-sm);
    background: var(--soft);
  }
  .checks li::before {
    content: ""; flex: none;
    width: 8px; height: 8px; border-radius: 50%;
    background: var(--ok);
    transform: translateY(4px);
  }
  .checks li.warn { background: var(--warn-soft) }
  .checks li.warn::before { background: var(--warn) }
  .checks li.bad { background: var(--err-soft); color: var(--err); font-weight: 600 }
  .checks li.bad::before { background: var(--err) }
  .checks b { font-family: var(--font-mono); font-weight: 600 }
  .legend { font-size: 11.5px; color: var(--muted); margin-top: 10px; line-height: 1.4 }

  /* ── Uncounted ──────────────────────────────────────────────────────────── */
  .uncounted {
    color: var(--muted); font-size: 13px;
    border: 1px dashed var(--line);
    border-radius: var(--r-lg);
    padding: 14px 18px;
    background: var(--card);
  }
  .unc-head {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 8px 12px; margin-bottom: 4px;
  }
  .uncounted h2 { font-size: 13.5px; font-weight: 600; color: var(--ink) }
  .uncounted p { margin-bottom: 10px }
  .unc-bar {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
    margin-bottom: 8px; padding-bottom: 8px; border-bottom: 1px solid var(--soft);
  }
  .unc-bar .picks { padding: 0; margin-right: auto }
  .unc-del-sel {
    padding: 4px 12px; border-radius: 999px;
    font: inherit; font-size: 12px; font-weight: 600;
    border: 1px solid var(--err-ring); background: var(--err-soft); color: var(--err);
    cursor: pointer; transition: background 120ms, border-color 120ms, color 120ms;
  }
  .unc-del-sel:hover:not(:disabled) { background: var(--err); border-color: var(--err); color: #fff }
  .unc-del-sel:disabled {
    border-color: var(--line); background: var(--soft); color: var(--muted); cursor: not-allowed;
  }
  .uncounted ul {
    list-style: none; margin: 0; padding: 0;
    font-family: var(--font-mono); font-size: 12.5px;
    display: grid; gap: 2px;
  }
  .uncounted li {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px;
    padding: 5px 8px; border-radius: var(--r-sm); transition: background 120ms;
  }
  .uncounted li:hover { background: var(--soft) }
  .unc-row { display: inline-flex; align-items: center; gap: 8px; cursor: pointer; flex: 1 1 auto; min-width: 0 }
  .unc-chk { width: 15px; height: 15px; margin: 0; accent-color: var(--err); cursor: pointer; flex-shrink: 0 }

  /* ── Empty State ────────────────────────────────────────────────────────── */
  .empty {
    color: var(--muted); background: var(--card);
    border: 2px dashed var(--line);
    border-radius: var(--r-lg);
    padding: 36px 28px; text-align: center;
    display: grid; gap: 8px; justify-items: center;
  }
  .empty-icon { width: 40px; height: 40px; color: var(--line-2) }
  .empty p { font-size: 14px; max-width: 300px; line-height: 1.5 }

  /* ── Delete Dialog ──────────────────────────────────────────────────────── */
  .deldlg {
    width: min(94vw, 440px);
    border: 1px solid var(--line);
    border-radius: var(--r-xl);
    padding: 24px;
    background: var(--card);
    color: var(--ink);
    box-shadow: var(--shadow-md);
  }
  .deldlg::backdrop { background: rgba(0,0,0,.55); backdrop-filter: blur(4px) }

  .deldlg-header {
    display: flex; align-items: flex-start; gap: 12px; margin-bottom: 14px;
  }
  .deldlg-err-icon {
    flex-shrink: 0;
    width: 36px; height: 36px;
    background: var(--err-soft);
    border: 1px solid var(--err-ring);
    border-radius: var(--r-md);
    display: flex; align-items: center; justify-content: center;
  }
  .deldlg-err-icon svg { width: 20px; height: 20px; stroke: var(--err); fill: none; stroke-width: 2 }
  .deldlg h2 { font-size: 17px; color: var(--err); line-height: 1.2 }
  .deldlg p { font-size: 13.5px; color: var(--muted); margin-bottom: 6px; line-height: 1.5 }

  .del-info { font-size: 13px !important }
  .del-what {
    font-weight: 700;
    font-family: var(--font-mono);
    font-size: 13px !important;
    color: var(--ink) !important;
    background: var(--soft);
    border: 1px solid var(--line);
    border-radius: var(--r-sm);
    padding: 6px 10px;
    display: block;
    margin-bottom: 10px !important;
  }

  .deldlg label {
    display: block;
    font-size: 12px; font-weight: 600;
    color: var(--muted);
    text-transform: uppercase; letter-spacing: .05em;
    margin: 14px 0 5px;
  }
  .deldlg input[name=confirm] {
    width: 100%; padding: 9px 12px;
    font-size: 14px; font-family: var(--font-mono);
    border: 1px solid var(--line); border-radius: var(--r-md);
    background: var(--bg); color: var(--ink);
    transition: border-color 150ms, box-shadow 150ms;
  }
  .deldlg input[name=confirm]:focus {
    border-color: var(--err); box-shadow: 0 0 0 3px rgba(220,38,38,.2); outline: none;
  }
  .del-btns {
    display: flex; gap: 10px; justify-content: flex-end; margin-top: 18px;
  }
  .del-btns button {
    padding: 9px 18px; border-radius: var(--r-md);
    font: inherit; font-size: 14px; font-weight: 600;
    cursor: pointer; border: 1px solid var(--line);
    background: var(--card); color: var(--ink);
    transition: background 150ms, border-color 150ms;
  }
  .del-btns button:hover { background: var(--soft); border-color: var(--line-2) }
  .del-btns .del-go {
    background: var(--err); border-color: var(--err); color: #fff;
    box-shadow: var(--shadow-sm);
  }
  .del-btns .del-go:hover:not(:disabled) { background: #b91c1c; border-color: #b91c1c }
  .del-btns .del-go:disabled {
    background: var(--line); border-color: var(--line);
    color: var(--muted); cursor: not-allowed; box-shadow: none;
  }
</style></head>
<body data-slot="%SLOT%" data-usable="%USABLE%" data-gap="%GAP%" data-bal="%BAL%">
<div class="wrap">

<header class="app-header">
  <div class="header-brand">
    <div class="brand-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24"><path d="M3 12h18M12 3v18M5 5l14 14M19 5 5 19"/></svg>
    </div>
    <div class="brand-text">
      <h1>Batch Reports</h1>
      <p class="sub">%NAME% &mdash; %ID%</p>
    </div>
  </div>
  <div class="header-controls">
    <div class="search-wrap">
      <svg class="search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <circle cx="11" cy="11" r="8"/><path d="m21 21-4.35-4.35"/>
      </svg>
      <input class="search" type="search" placeholder="Find batch&hellip;" aria-label="Find batch number" autocomplete="off">
    </div>
  </div>
</header>

<div class="tabs-wrap">
  %TABS%
  %LAN%
</div>

%MESSAGE%
<main>%CARDS%</main>
</div>

<script>
const B = document.body.dataset, SLOT = +B.slot, USABLE = +B.usable, GAP = +B.gap, BAL = B.bal;
const list = document.querySelector('.batches');
try { list.scrollTop = +sessionStorage.getItem('lb_scroll_' + BAL) || 0; } catch {}
addEventListener('beforeunload', () => { try { sessionStorage.setItem('lb_scroll_' + BAL, list.scrollTop); } catch {} });
function place(hs, start) {
  let off = (start - 1) * SLOT, page = 1; const spots = [];
  for (const h of hs) { if (off + h > USABLE + 1e-9 && off > 0) { page++; off = 0; } spots.push([page, off]); off += h + GAP; }
  return spots;
}
function update(form) {
  const picked = [...form.querySelectorAll('input[name=cycle]:checked')];
  const start = +form.querySelector('input[name=start]:checked').value;
  const go = form.querySelector('.go');
  go.disabled = !picked.length;
  go.textContent = picked.length ? `Generate PDF \u00b7 ${picked.length} cycle${picked.length > 1 ? 's' : ''}` : 'Select a cycle to print';
  const area = form.querySelector('.sheet .area'); area.innerHTML = '';
  const k = 100 / USABLE, add = (cls, top, h, text) => {
    const d = document.createElement('div'); d.className = 'blk ' + cls;
    d.style.top = top * k + '%'; d.style.height = Math.max(h * k, 3) + '%'; d.textContent = text; area.append(d); };
  if (start > 1) add('old', 0, (start - 1) * SLOT - GAP, 'printed');
  const spots = place(picked.map(c => +c.dataset.h), start);
  spots.forEach(([p, off], i) => { if (p === 1) add('new', off, +picked[i].dataset.h, 'C' + picked[i].value); });
  const pages = spots.length ? spots[spots.length - 1][0] : 1;
  form.querySelector('.pinfo').innerHTML = !picked.length ? 'Nothing selected'
    : `<b>${pages} page${pages > 1 ? 's' : ''}</b>` + (pages > 1 ? ` \u00b7 ${spots.filter(s => s[0] > 1).length} cycle(s) on a new sheet` : '');
}
document.querySelectorAll('form.batchform').forEach(form => {
  form.addEventListener('change', e => {
    if (e.target.dataset.unlocks) {
      const c = document.getElementById(e.target.dataset.unlocks);
      c.disabled = !e.target.checked; c.checked = e.target.checked;
      c.closest('.cycle').classList.toggle('locked', !e.target.checked);
    }
    form.dataset.dirty = 1; update(form);
  });
  form.addEventListener('input', () => form.dataset.dirty = 1);
  form.querySelectorAll('[data-pick]').forEach(b => b.addEventListener('click', () => {
    form.querySelectorAll('input[name=cycle]').forEach(c => {
      if (c.disabled) return;
      c.checked = b.dataset.pick === 'all' || (b.dataset.pick === 'new' && c.dataset.new === '1') || b.dataset.pick === 'none' ? false : c.checked;
      if (b.dataset.pick === 'all') c.checked = true;
      if (b.dataset.pick === 'new') c.checked = c.dataset.new === '1';
      if (b.dataset.pick === 'none') c.checked = false;
    });
    form.dataset.dirty = 1; update(form);
  }));
  form.addEventListener('submit', () => setTimeout(() => location.reload(), 1500));
  update(form);
});
const search = document.querySelector('.search');
search.addEventListener('input', () => {
  const q = search.value.trim().toUpperCase();
  let opened = false;
  document.querySelectorAll('details.batch').forEach(d => {
    d.hidden = q && !d.dataset.key.toUpperCase().includes(q);
    if (q && !d.hidden && !opened) { d.open = true; opened = true; }
  });
});
document.querySelectorAll('details.batch').forEach(d => d.addEventListener('toggle', () => {
  if (d.open) document.querySelectorAll('details.batch[open]').forEach(o => { if (o !== d) o.open = false; });
}));
search.addEventListener('keydown', e => { if (e.key === 'Escape') { search.value = ''; search.dispatchEvent(new Event('input')); } });

const cam = document.querySelector('.cam'), checks = document.querySelector('.checks'), upd = document.querySelector('.upd');
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const hhmm = iso => iso ? iso.slice(11, 19) : '';
async function live() {
  let s;
  try { s = await (await fetch('/status.json?b=' + BAL, {cache: 'no-store'})).json(); } catch { s = {age_sec: null}; }
  const items = [], running = s.age_sec !== null && s.age_sec < 10;
  if (!running) {
    items.push(['bad', s.updated ? `Recorder stopped \u2014 last seen ${hhmm(s.updated)}. Presses are NOT being recorded.`
                                 : 'Recorder not running \u2014 presses are NOT being recorded.']);
  } else {
    items.push(['', `Recorder running since ${hhmm(s.started)}`]);
    if (s.frame_age_sec === null || s.frame_age_sec > 10)
      items.push(['bad', s.frame_age_sec === null ? 'Camera: no picture yet' : `Camera: no picture for ${Math.round(s.frame_age_sec)}\u202fs`]);
    else items.push(['', 'Camera OK']);
    items.push(s.display_found ? ['', 'Balance display found'] : ['warn', 'Balance display not found \u2014 view blocked or balance moved']);
    items.push(s.switch_lit ? ['warn', 'Switch pressed'] : ['', 'Switch ready']);
    items.push(s.batch_error ? ['bad', `Batch reading OFF \u2014 ${esc(s.batch_error)}`]
               : s.batch ? ['', `Batch sheet: <b>${esc(s.batch)}</b>`] : ['warn', 'Batch sheet: not read right now']);
  }
  const p = s.last_press;
  if (p) items.push(['', `Last press ${hhmm(p.time)}: <b>${p.weight ? esc(p.weight) + '\u202f' + esc(p.unit) : 'no weight'}</b>` +
                         (p.status && !p.status.startsWith('ok') ? ` (${esc(p.status)})` : '') + (p.batch ? ` \u00b7 ${esc(p.batch)}` : '')]);
  checks.innerHTML = items.map(([c, t]) => `<li class="${c}" role="${c === 'bad' ? 'alert' : ''}">${t}</li>`).join('');
  upd.textContent = running ? '' : '(not updating)';
  const src = `/live.jpg?b=${BAL}&t=${Date.now()}`;
  if (running) cam.src = src;
  if (dlg.open) overlay(s, running, src);
}
const dlg = document.querySelector('.camdlg'), big = dlg.querySelector('.big'), qd = c => dlg.querySelector(c);
function overlay(s, running, src) {
  if (running) big.src = src;
  const set = (c, html, cls = '') => { const e = qd(c); e.innerHTML = html; e.className = c.slice(1) + (cls ? ' ' + cls : ''); };
  set('.ov-live', running ? `LIVE ${hhmm(s.updated)}` : `STOPPED${s.updated ? ' since ' + hhmm(s.updated) : ''}`, running ? 'ov-live good' : 'ov-live bad');
  set('.ov-batch', s.batch_error ? 'OFF' : s.batch ? esc(s.batch) : 'not read', s.batch_error ? 'v bad' : s.batch ? 'v' : 'v warn');
  const p = s.last_press;
  set('.ov-tab', `Tablet <b>${s.tablet_no ?? '\u2013'}</b>`);
  set('.ov-weight', p ? (p.weight ? `${esc(p.weight)}\u202f${esc(p.unit)}` : 'no weight') : '\u2013', 'v big-w' + (p && !p.weight ? ' warn' : ''));
  set('.ov-press', p ? `${hhmm(p.time)}${p.batch ? ' \u00b7 ' + esc(p.batch) : ''}` +
                       (p.status && !p.status.startsWith('ok') ? ` \u00b7 <span class="warn">${esc(p.status)}</span>` : '') : 'no press yet');
  set('.ov-switch', running && s.switch_lit ? 'Switch PRESSED' : 'Switch ready', running && s.switch_lit ? 'bad' : '');
  set('.ov-display', !running ? '' : s.frame_age_sec === null || s.frame_age_sec > 10 ? 'Camera: no picture'
                     : s.display_found ? 'Display found' : 'Display not found', !running ? '' :
                     s.frame_age_sec === null || s.frame_age_sec > 10 ? 'bad' : s.display_found ? 'good' : 'warn');
}
document.querySelector('.camopen').addEventListener('click', () => { dlg.showModal(); live(); });
qd('.close').addEventListener('click', () => dlg.close());
dlg.addEventListener('click', e => { if (e.target === dlg) dlg.close(); });
live(); setInterval(live, 1000);

const deldlg = document.querySelector('.deldlg'), delIn = deldlg.querySelector('[name=confirm]'), delGo = deldlg.querySelector('.del-go');
const delCids = deldlg.querySelector('.del-cids');
function openDelDialog(batch, cids, label, infoText) {
  deldlg.querySelector('.del-what').textContent = label;
  if (infoText) deldlg.querySelector('.del-info').textContent = infoText;
  deldlg.querySelector('[name=batch]').value = batch;
  deldlg.querySelector('[name=b]').value = BAL;
  delCids.innerHTML = '';
  for (const cid of cids) {
    const inp = document.createElement('input');
    inp.type = 'hidden'; inp.name = 'cid'; inp.value = cid;
    delCids.append(inp);
  }
  delIn.value = ''; delGo.disabled = true; deldlg.showModal(); delIn.focus();
}
document.querySelectorAll('.del').forEach(b => b.addEventListener('click', () => {
  openDelDialog(b.dataset.batch, [b.dataset.cid], b.dataset.label, deldlg.dataset.defaultInfo);
}));
const uncBox = document.querySelector('.uncounted');
if (uncBox) {
  const uncChks = [...uncBox.querySelectorAll('.unc-chk')];
  const delSelBtn = uncBox.querySelector('.unc-del-sel');
  const syncUnc = () => {
    const picked = uncChks.filter(c => c.checked);
    if (!delSelBtn) return;
    delSelBtn.disabled = !picked.length;
    delSelBtn.textContent = picked.length ? `Delete selected (${picked.length})` : 'Delete selected';
  };
  uncChks.forEach(c => c.addEventListener('change', syncUnc));
  uncBox.querySelectorAll('[data-unc-pick]').forEach(b => b.addEventListener('click', () => {
    const all = b.dataset.uncPick === 'all';
    uncChks.forEach(c => { c.checked = all; });
    syncUnc();
  }));
  if (delSelBtn) delSelBtn.addEventListener('click', () => {
    const picked = uncChks.filter(c => c.checked);
    if (!picked.length) return;
    const presses = picked.reduce((sum, c) => sum + (+c.dataset.presses || 0), 0);
    const label = picked.length === 1
      ? picked[0].dataset.label
      : `${picked.length} not-counted cycles (${presses} press${presses === 1 ? '' : 'es'} total)`;
    openDelDialog('', picked.map(c => c.value), label,
      `All ${picked.length} selected cycle${picked.length === 1 ? '' : 's'} will be moved to data/${uncBox.dataset.deleted}.`);
  });
  syncUnc();
}
delIn.addEventListener('input', () => delGo.disabled = delIn.value.trim().toLowerCase() !== 'delete');
deldlg.querySelector('.del-cancel').addEventListener('click', () => deldlg.close());
if (document.querySelector('.chip.live')) setInterval(() => {
  if (!document.querySelector('form[data-dirty]') && !search.value && !dlg.open && !deldlg.open && !document.querySelector('.unc-chk:checked')) location.reload(); }, 20000);
</script>
</body></html>"""


def lan_urls() -> list[str]:
    """Addresses other devices on the network can open: by IP and by PC name."""
    if HOST in ("127.0.0.1", "localhost"):
        return []
    # The plant LAN has no internet gateway and this PC has virtual adapters too, so the
    # LAN interface is the one that reaches the camera/NVR; the internet route is a fallback.
    camera = urlparse(dotenv_values(ROOT / ".env")
                      .get("LIVE_BALANCE_RTSP_URL") or "").hostname
    ip = ""
    for target in filter(None, (camera, "8.8.8.8")):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 1))  # no packet is sent: only picks the interface
                ip = s.getsockname()[0]
                break
        except OSError:
            continue
    urls = [f"http://{ip}:{PORT}/"] if ip and not ip.startswith("127.") else []
    return urls + [f"http://{socket.gethostname()}:{PORT}/"]


def load_prints() -> list[dict]:
    try:
        return json.loads((REPORT_DIR / PRINTS_JSON).read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return []


def save_print(entry: dict) -> None:
    prints = load_prints() + [entry]
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REPORT_DIR / (PRINTS_JSON + ".tmp")
    tmp.write_text(json.dumps(prints, indent=1), encoding="utf-8")
    tmp.replace(REPORT_DIR / PRINTS_JSON)  # atomic: never a half-written history


def _rewrite_prints_cid(scale: balance.Scale, batch: str, old_cid: str, new_cid: str) -> None:
    """Keep prints.json in sync when a cycle's first-tablet timestamp (cycle_id) is shifted."""
    prints = load_prints()
    changed = False
    for p in prints:
        if p.get("batch") == batch and p.get("balance", "centre") == scale.key:
            cids = p.get("cycles") or []
            if old_cid in cids:
                p["cycles"] = [new_cid if c == old_cid else c for c in cids]
                changed = True
    if changed:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
        tmp = REPORT_DIR / (PRINTS_JSON + ".tmp")
        tmp.write_text(json.dumps(prints, indent=1), encoding="utf-8")
        tmp.replace(REPORT_DIR / PRINTS_JSON)


def esc(s) -> str:
    return html.escape(str(s))


_products: dict[str, str] = {}  # last good read of PRODUCT_LIST; empty until one worked


def watch_products() -> None:
    """Off the request threads: opening a share whose PC is off can block for many seconds,
    and the page must still answer. A failed read keeps the last good list."""
    global _products
    ok = None
    while True:
        try:
            _products = report.read_product_names(PRODUCT_LIST)
            if ok is not True:
                log.info("Product names: %d batches from %s", len(_products), PRODUCT_LIST)
            ok = True
        except Exception as e:  # share off, file replaced or half written: names are typed by hand instead
            if ok is not False:
                log.warning("Product names not read from %s (%s): using %d names from the last good read",
                            PRODUCT_LIST, e, len(_products))
            ok = False
        time.sleep(PRODUCT_EVERY_SEC)


def cycle_row(i: int, key: str, rep: report.BatchReport, reps: list, live: bool, in_pdf: str | None) -> str:
    n, cid = len(rep.tablets), f"c-{i}-{rep.cycle}"
    first, last = rep.tablets[0].time, rep.tablets[-1].time
    notes = []
    if live:
        chip = f'<span class="chip live">weighing &middot; {n} so far</span>'
    elif rep.complete:
        chip = f'<span class="chip ok">{n}/{rep.expected} &#10003;</span>'
    else:
        chip = f'<span class="chip bad">{n}/{rep.expected} &#10007;</span>'
        notes += rep.hints()
        j = reps.index(rep)  # accidental tare: two short cycles in a row that add up to a full one
        for k in (j - 1, j + 1):
            if 0 <= k < len(reps) and not reps[k].complete and n + len(reps[k].tablets) in report.CYCLE_SIZES:
                lo, hi = sorted((rep.cycle, reps[k].cycle))
                notes.append(f"cycles {lo} and {hi} add up to {n + len(reps[k].tablets)}: balance tared mid-cycle?")
    if not live:
        if blanks := sum(t.weight_mg is None for t in rep.tablets):
            notes.append(f"{blanks} weight(s) to fill in by hand")
        if rep.repeats:
            notes.append(f"{rep.repeats} repeat press(es) not counted")
        for s in rep.nothing_added:
            if s.empty_pan:
                notes.append(f"Press at {s.time:%H:%M:%S} not counted: empty pan ({s.reading_g:.3f} g)")
            else:
                gap = ("" if s.gap_sec is None else
                       f", {int(s.gap_sec // 60)} min {int(s.gap_sec % 60)} s after the previous press"
                       if s.gap_sec >= 60 else f", {s.gap_sec:.0f} s after the previous press")
                notes.append(f"Press at {s.time:%H:%M:%S} not counted: reading "
                             f"{'rose' if s.change_mg >= 0 else 'fell'} {abs(s.change_mg)} mg with no tablet added{gap}")
        if out := len(rep.outside()):
            notes.append(f"{out} tablet(s) outside limits")
    usable = rep.complete and not live
    checked = " checked" if usable and not in_pdf else ""
    disabled = "" if usable else " disabled"
    avg = f"avg {rep.average:.2f} mg" if rep.average is not None else "no reading"
    anyway = ("" if rep.complete or live else
              f'<label class="anyway"><input type="checkbox" data-unlocks="{cid}"> include anyway</label>')
    return f"""<div class="cycle{'' if usable else ' locked'}">
<label class="crow" for="{cid}">
  <input type="checkbox" name="cycle" value="{rep.cycle}" id="{cid}" data-h="{report.block_mm(rep)}"
         data-new="{0 if in_pdf else 1}"{checked}{disabled}>
  <span><span class="cname">Cycle {rep.cycle}</span><br>
    <span class="ctime">{first:%d-%m-%Y} &middot; {first:%H:%M}&ndash;{last:%H:%M} &middot; {avg}</span></span>
  <span class="cside">{chip}{f'<span class="inpdf">In PDF {esc(in_pdf)}</span>' if in_pdf else ''}</span>
</label>
{('<ul class="notes">' + ''.join(f'<li>{esc(x)}</li>' for x in notes) + '</ul>') if notes else ''}
{anyway}
{'' if live else f'''<div class="cact"><button type="button" class="del" data-batch="{esc(key)}" data-cid="{report.cycle_id(rep)}"
  data-label="{esc(f"{key} - Cycle {rep.cycle} - {first:%d-%m-%Y %H:%M}-{last:%H:%M} - {n} tablets")}">Delete cycle</button></div>'''}
</div>"""


def card(i: int, key: str, rows: list[dict], prints: list[dict], now: datetime, scale: balance.Scale) -> tuple[str, int]:
    reps = report.build_cycles(key, rows)
    if not reps:
        return "", -1
    # prints from before there was more than one balance have no "balance": all centre
    mine = [p for p in prints if p.get("batch") == key and p.get("balance", "centre") == scale.key]
    made = {}  # cycle id -> when it was last put in a PDF
    for p in mine:
        for c in p.get("cycles", []):
            made[c] = p["time"]
    last_print = mine[-1] if mine else None
    lastrep = reps[-1]
    live_last = (not lastrep.complete and (now - lastrep.tablets[-1].time).total_seconds() < IN_PROGRESS_SEC)
    rows_html, pending = [], 0
    for rep in reps:
        live = rep is lastrep and live_last
        when = made.get(report.cycle_id(rep))
        when = datetime.fromisoformat(when).strftime("%d-%m %H:%M") if when else None
        pending += rep.complete and not live and not when
        rows_html.append(cycle_row(i, key, rep, reps, live, when))

    nxt = last_print["next"] if last_print else 1
    nxt = nxt if 1 <= nxt <= report.START_POSITIONS else 1  # PDFs made before a layout change
    if last_print:
        nums = last_print.get("numbers", [])
        hint = (f"Last PDF ({datetime.fromisoformat(last_print['time']):%d-%m %H:%M}): "
                f"cycle{'s' if len(nums) > 1 else ''} {', '.join(map(str, nums))} from position "
                f"{last_print['start']}. "
                + ("That sheet is full: start a new one." if nxt == 1 else
                   f"Continue on that sheet at position {nxt}, or choose 1 for a new sheet."))
    else:
        hint = (f"1 = top of a new sheet. 2-{report.START_POSITIONS} continue a part-printed sheet "
                "below the cycles on it.")
    seg = "".join(f'<label><input type="radio" name="start" value="{n}"{" checked" if n == nxt else ""}>{n}</label>'
                  for n in range(1, report.START_POSITIONS + 1))
    product = esc(last_print.get("product", "")) if last_print else ""
    listed = _products.get(key)
    product_field = (
        f'<input type="text" id="p-{i}" value="{esc(listed)}" readonly>'
        '<p class="hint">From the batch list.</p>' if listed else
        f'<input type="text" id="p-{i}" name="product" maxlength="60" autocomplete="off" value="{product}" '
        'placeholder="optional"><p class="hint">Not in the batch list: type it here.</p>')

    title = f'<span class="bno">{esc(key)}</span>'
    d0, d1 = reps[0].tablets[0].time, lastrep.tablets[-1].time
    days = f"{d0:%d-%m-%Y}" if d0.date() == d1.date() else f"{d0:%d-%m}&ndash;{d1:%d-%m-%Y}"
    if live_last:
        state = '<span class="chip live">weighing now</span>'
    elif pending:
        state = f'<span class="chip ok">{pending} ready to print</span>'
    else:
        state = '<span class="chip done">all cycles in a PDF</span>'
    prio = 3 if live_last else 2 if pending else (1 if i == 0 else 0)
    return f"""<details class="batch" name="batch-accordion" data-key="{esc(key)}"%OPEN%>
<summary>{title}<span class="meta">{len(reps)} cycle{'s' if len(reps) > 1 else ''} &middot; {days} &middot; last press {d1:%H:%M}</span>
  <span class="state">{state}</span></summary>
<form class="batchform" method="get" action="/pdf" target="_blank">
<input type="hidden" name="batch" value="{esc(key)}"><input type="hidden" name="b" value="{scale.key}">
<div class="body">
  <div class="cycles">
    <div class="picks"><span class="pick-label">Select:</span><button type="button" data-pick="new">Not in PDF</button><span class="sep">&middot;</span><button type="button" data-pick="all">All complete</button><span class="sep">&middot;</span><button type="button" data-pick="none">None</button></div>
    {''.join(rows_html)}
  </div>
  <div class="panel">
    <div><label class="f" for="p-{i}">Product name</label>
      {product_field}</div>
    <div><span class="seg-label" id="s-{i}">Start position on sheet</span>
      <div class="seg" role="radiogroup" aria-labelledby="s-{i}">{seg}</div>
      <p class="hint">{esc(hint)}</p></div>
    <div class="prev"><div class="sheet" aria-hidden="true"><div class="area"></div></div>
      <div class="plegend"><span class="pinfo"></span>
        <span><b>Striped:</b> already printed</span><span><b>Blue:</b> this print</span></div></div>
    <button class="go" type="submit">Select a cycle to print</button>
    <p class="tip">Print at 100% (Actual size) so positions line up on a part-printed sheet.</p>
  </div>
</div></form></details>""", prio


def read_live(path: Path) -> bytes:
    """A live file the recorder swaps in every second; on Windows a read at the instant of
    the swap is refused, so retry briefly rather than show 'recorder not running'."""
    for _ in range(5):
        try:
            return path.read_bytes()
        except PermissionError:
            time.sleep(0.02)
    return path.read_bytes()


def live_status(scale: balance.Scale) -> dict:
    """Recorder status for the Live panel; age_sec is measured on this PC, so a viewing
    device with a wrong clock cannot make a running recorder look stopped."""
    path = scale.live_dir / "status.json"
    try:
        status = json.loads(read_live(path))
        status["age_sec"] = round(datetime.now().timestamp() - path.stat().st_mtime, 1)
    except (OSError, ValueError):
        status = {"age_sec": None}
    try:  # tared / empty pan: the next press starts a new cycle, so none weighed yet
        empty = float(status.get("display_weight")) <= 0
    except (TypeError, ValueError):
        empty = False
    status["tablet_no"] = 0 if empty else tablet_count(scale)
    return status


_tablets: dict[str, tuple[int, int | None]] = {}  # balance -> (press log mtime, count)


def tablet_count(scale: balance.Scale) -> int | None:
    """Tablets in the cycle being weighed, recounted only when the press log changes
    (the Live panel asks every second, per viewer)."""
    try:
        mtime = scale.press_csv.stat().st_mtime_ns
    except OSError:
        return None
    if _tablets.get(scale.key, (None,))[0] != mtime:
        _tablets[scale.key] = (mtime, report.latest_tablet_count(scale.press_csv))
    return _tablets[scale.key][1]


LIVE_PANEL = """<section class="live" aria-label="Live view">
  <button type="button" class="camopen" aria-haspopup="dialog" title="Open full-screen live view">
    <img class="cam" src="/live.jpg?b=%BAL%" alt="Live camera view of the %NAME% balance" width="248" height="352">
    <span class="enlarge">
      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>
      Enlarge
    </span>
  </button>
  <div class="health">
    <h2>
      <span class="live-title">Live Status</span>
      <span class="upd"></span>
    </h2>
    <ul class="checks" role="status" aria-atomic="false" aria-live="polite"><li>Loading&hellip;</li></ul>
    <p class="legend">Green dot: balance display found &middot; orange: not accepted yet &middot; switch LED goes red while pressed</p>
  </div>
</section>
<dialog class="camdlg" aria-label="Large live view of the %NAME% balance">
  <div class="stage">
    <img class="big" alt="Live camera view of the %NAME% balance">
    <div class="ov tl"><span class="k">Batch</span><span class="v ov-batch">&ndash;</span></div>
    <div class="ov tr"><span class="ov-live">&hellip;</span></div>
    <div class="ov bl"><span class="ov-tab">Tablet <b>&ndash;</b></span>
      <span class="k">Last press</span><span class="v big-w ov-weight">&ndash;</span><span class="ov-press"></span></div>
    <div class="ov br"><span class="ov-switch"></span><span class="ov-display"></span></div>
    <button type="button" class="close" aria-label="Close live view">&times;</button>
  </div>
</dialog>"""


def uncounted_note(cycles: list[list[dict]], now: datetime, deleted_name: str = "") -> str:
    """Cycles left out because no batch sheet was read during them (page only, never PDF)."""
    items, deletable = [], 0
    for cyc in sorted(cycles, key=lambda c: c[0]["press_time"], reverse=True):
        t0, t1 = (datetime.fromisoformat(cyc[i]["press_time"]) for i in (0, -1))
        presses = sum(r["status"] not in report.NOT_TABLETS for r in cyc)
        live = (now - t1).total_seconds() < IN_PROGRESS_SEC
        why = "being weighed, batch sheet not read yet" if live else "no batch sheet seen"
        label = f"Not counted - {t0:%d-%m-%Y %H:%M}-{t1:%H:%M} - {presses} press{'es' if presses != 1 else ''}"
        cid = esc(cyc[0]["press_time"])
        if live:
            chk = ""
            del_btn = ""
        else:
            deletable += 1
            chk = (f'<input type="checkbox" class="unc-chk" value="{cid}" '
                   f'data-presses="{len(cyc)}" data-label="{esc(label)}" aria-label="Select {esc(label)}">')
            del_btn = (f'<button type="button" class="del" data-batch="" data-cid="{cid}" '
                       f'data-label="{esc(label)}">Delete cycle</button>')
        txt = f"{t0:%d-%m-%Y %H:%M}&ndash;{t1:%H:%M} &middot; {presses} press{'es' if presses != 1 else ''} &middot; {why}"
        row = f'<label class="unc-row">{chk}<span>{txt}</span></label>' if chk else f'<span class="unc-row">{txt}</span>'
        items.append(f"<li>{row}{del_btn}</li>")
    if not items:
        return ""
    bar = (
        '<div class="unc-bar">'
        '<div class="picks"><span class="pick-label">Select:</span>'
        '<button type="button" data-unc-pick="all">All</button>'
        '<span class="sep">&middot;</span>'
        '<button type="button" data-unc-pick="none">None</button></div>'
        '<button type="button" class="unc-del-sel" disabled>Delete selected</button>'
        '</div>'
        if deletable else ""
    )
    return (f'<section class="uncounted" data-deleted="{esc(deleted_name)}">'
            f'<div class="unc-head"><h2>Not counted ({len(items)} cycle{"s" if len(items) > 1 else ""})</h2></div>'
            "<p>No batch number was read from the sheet during these cycles, so they belong to no "
            f"batch and are left out of the reports.</p>{bar}<ul>" + "".join(items) + "</ul></section>")


DELETE_DIALOG = """<dialog class="deldlg" aria-labelledby="del-title" data-default-info="Presses will be moved to data/%DELETED% &mdash; the cycle leaves all reports and PDFs, and later cycles are renumbered.">
<form method="post" action="/delete">
  <div class="deldlg-header">
    <div class="deldlg-err-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg>
    </div>
    <div>
      <h2 id="del-title">Delete this cycle?</h2>
      <p class="del-info">Presses will be moved to data/%DELETED% &mdash; the cycle leaves all reports and PDFs, and later cycles are renumbered.</p>
    </div>
  </div>
  <code class="del-what"></code>
  <input type="hidden" name="batch"><input type="hidden" name="b"><span class="del-cids"></span>
  <label for="del-confirm">Type <b>delete</b> to confirm</label>
  <input id="del-confirm" name="confirm" autocomplete="off" spellcheck="false" placeholder="delete">
  <div class="del-btns">
    <button type="button" class="del-cancel">Cancel</button>
    <button type="submit" class="del-go" disabled>Delete cycle</button>
  </div>
</form>
</dialog>"""


def render(scale: balance.Scale, message: str = "", ok: bool = False) -> str:
    groups, uncounted = report.split_log(scale.press_csv)
    prints, now = load_prints(), datetime.now()
    order = sorted(groups.items(), key=lambda kv: kv[1][-1]["press_time"], reverse=True)
    built = [card(i, k, rows, prints, now, scale) for i, (k, rows) in enumerate(order)]
    best = max((idx for idx, (_, p) in enumerate(built) if p >= 0), key=lambda idx: built[idx][1], default=-1)
    cards = "".join(html_c.replace("%OPEN%", " open" if idx == best else "", 1) for idx, (html_c, _) in enumerate(built))
    cards = (f'<aside class="side">{LIVE_PANEL}</aside><section class="batches" aria-label="Batches">'
             + (cards or '<div class="empty">'
                         '<svg class="empty-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/><rect x="9" y="3" width="6" height="4" rx="1"/><line x1="9" y1="12" x2="15" y2="12"/><line x1="9" y1="16" x2="13" y2="16"/></svg>'
                         '<p>No batches yet. Weigh with the batch sheet beside the balance &mdash; batches appear here automatically.</p></div>')
             + uncounted_note(uncounted, now, scale.deleted_csv.name) + "</section>"
             + DELETE_DIALOG.replace("%DELETED%", scale.deleted_csv.name))
    current = ' aria-current="page"'
    tabs = '<nav class="tabs" aria-label="Balance">' + "".join(
        f'<a href="/?b={s.key}"{current if s is scale else ""}>{s.name}'
        f'<small>{esc("/".join(s.balance_id.split("/")[-2:]))}</small></a>'  # ADR/QC/AB/001 -> AB/001
        for s in balance.SCALES.values()) + "</nav>"
    lan_html = ('<p class="lan">Also on: ' + " &middot; ".join(
        f'<a href="{esc(u)}">{esc(u)}</a>' for u in lan_urls()) + "</p>" if lan_urls() else "")
    return (PAGE.replace("%CARDS%", cards).replace("%TABS%", tabs)
            .replace("%BAL%", scale.key).replace("%NAME%", scale.name).replace("%ID%", esc(scale.balance_id))
            .replace("%SLOT%", str(report.SLOT_MM)).replace("%USABLE%", str(report.USABLE_MM))
            .replace("%GAP%", str(report.CYCLE_GAP))
            .replace("%LAN%", lan_html)
            .replace("%MESSAGE%", f'<p class="banner{" ok" if ok else ""}" role="alert"><span class="banner-icon" aria-hidden="true">'
                     + ('&#10003;' if ok else '&#9888;&#65039;') + f'</span>{esc(message)}</p>'
                     if message else ""))


def scale_of(q: dict) -> balance.Scale:
    """The balance a request is about (?b=left); the default one if missing or unknown."""
    b = q.get("b", [balance.DEFAULT])
    return balance.SCALES.get(b[0] if isinstance(b, list) else b, balance.SCALES[balance.DEFAULT])


class Handler(BaseHTTPRequestHandler):
    def _send(self, body: bytes, ctype: str, status: int = 200, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _not_found(self) -> None:
        self._send(b"not found", "text/plain", 404)

    def _admin_page(self, scale: balance.Scale | None = None, msg: str = "", ok: bool = True,
                    sel_batch: str = "", sel_cid: str = "") -> None:
        scale = scale or balance.SCALES[balance.DEFAULT]
        groups, _ = report.split_log(scale.press_csv)
        now = datetime.now()
        order = sorted(groups.items(), key=lambda kv: kv[1][-1]["press_time"], reverse=True)

        # Build batch/cycle metadata for both HTML rendering and JS live preview / overlap check
        batches_ui = []
        all_ranges = []
        selected = None
        for key, rows in order:
            reps = report.build_cycles(key, rows)
            if not reps:
                continue
            cyc_items = []
            for rep in reps:
                t0, t1 = rep.tablets[0].time, rep.tablets[-1].time
                cid = report.cycle_id(rep)
                live = (not rep.complete and rep is reps[-1] and (now - t1).total_seconds() < IN_PROGRESS_SEC)
                dur_s = max(0, int((t1 - t0).total_seconds()))
                all_ranges.append({"batch": key, "cycle": rep.cycle, "cid": cid,
                                   "min_s": int(t0.timestamp()), "max_s": int(t1.timestamp())})
                item = {
                    "batch": key, "cycle": rep.cycle, "cid": cid,
                    "n": len(rep.tablets), "expected": rep.expected,
                    "complete": rep.complete, "live": live,
                    "t0": t0, "t1": t1, "dur_s": dur_s,
                    "t0_local": t0.strftime("%Y-%m-%dT%H:%M:%S"),
                    "t0_disp": t0.strftime("%d-%m-%Y %H:%M:%S"),
                    "t1_disp": t1.strftime("%d-%m-%Y %H:%M:%S"),
                }
                cyc_items.append(item)
                if not live and selected is None:
                    selected = item
                if key == sel_batch and cid == sel_cid:
                    selected = item
            batches_ui.append((key, cyc_items))

        # Also include uncounted cycles in overlap check so shifts can't collide with them
        _, uncounted = report.split_log(scale.press_csv)
        for uc in uncounted:
            if uc:
                u0 = datetime.fromisoformat(uc[0]["press_time"])
                u1 = datetime.fromisoformat(uc[-1]["press_time"])
                all_ranges.append({"batch": "(not counted)", "cycle": 0, "cid": uc[0]["press_time"],
                                   "min_s": int(u0.timestamp()), "max_s": int(u1.timestamp())})

        def fmt_dur(sec: int) -> str:
            h, rem = divmod(sec, 3600)
            m, s = divmod(rem, 60)
            return (f"{h}h {m}m {s}s" if h else f"{m}m {s}s")

        current = ' aria-current="page"'
        tabs = '<nav class="tabs" aria-label="Balance">' + "".join(
            f'<a href="{esc(ADMIN_PATH)}?b={s.key}"{current if s is scale else ""}>{s.name}'
            f'<small>{esc("/".join(s.balance_id.split("/")[-2:]))}</small></a>'
            for s in balance.SCALES.values()
        ) + "</nav>"

        banner = (
            f'<p class="banner{" ok" if ok else ""}" role="alert">'
            f'<span class="banner-icon" aria-hidden="true">{"&#10003;" if ok else "&#9888;&#65039;"}</span>'
            f'{esc(msg)}</p>'
            if msg else ""
        )

        batch_blocks = []
        for key, cycs in batches_ui:
            rows_html = []
            for c in cycs:
                is_sel = selected and selected["batch"] == key and selected["cid"] == c["cid"]
                chip = (f'<span class="chip live">weighing &middot; {c["n"]}</span>' if c["live"]
                        else f'<span class="chip ok">{c["n"]}/{c["expected"]}</span>' if c["complete"]
                        else f'<span class="chip bad">{c["n"]}/{c["expected"]}</span>')
                btn = (
                    '<button type="button" class="btn-sm" disabled title="Wait until weighing finishes">Live</button>'
                    if c["live"] else
                    f'<button type="button" class="btn-sm pick-cyc" '
                    f'data-batch="{esc(key)}" data-cid="{esc(c["cid"])}" data-cycle="{c["cycle"]}" '
                    f'data-t0="{esc(c["t0_local"])}" data-t0d="{esc(c["t0_disp"])}" '
                    f'data-t1d="{esc(c["t1_disp"])}" data-dur="{c["dur_s"]}" '
                    f'data-durs="{esc(fmt_dur(c["dur_s"]))}" data-count="{c["n"]}/{c["expected"]}">'
                    f'Shift time</button>'
                )
                rows_html.append(
                    f'<tr class="cyc-row{" sel" if is_sel else ""}" data-batch="{esc(key)}" data-cid="{esc(c["cid"])}">'
                    f'<td class="c-no">Cycle {c["cycle"]}</td>'
                    f'<td>{chip}</td>'
                    f'<td class="mono">{esc(c["t0_disp"])}</td>'
                    f'<td class="mono">{esc(c["t1_disp"])}</td>'
                    f'<td class="mono muted">{esc(fmt_dur(c["dur_s"]))}</td>'
                    f'<td class="c-act">{btn}</td></tr>'
                )
            batch_blocks.append(
                f'<section class="bcard" data-key="{esc(key)}">'
                f'<div class="bhead"><span class="bno">{esc(key)}</span>'
                f'<span class="meta">{len(cycs)} cycle{"s" if len(cycs) != 1 else ""}</span></div>'
                f'<div class="tbl-wrap"><table><thead><tr>'
                f'<th>Cycle</th><th>Tablets</th><th>1st Tablet</th><th>Last Tablet</th><th>Duration</th><th></th>'
                f'</tr></thead><tbody>{"".join(rows_html)}</tbody></table></div></section>'
            )

        sel_batch_v = selected["batch"] if selected else ""
        sel_cid_v = selected["cid"] if selected else ""
        sel_cycle_v = str(selected["cycle"]) if selected else "-"
        sel_count_v = f'{selected["n"]}/{selected["expected"]}' if selected else "-"
        sel_t0_local = selected["t0_local"] if selected else ""
        sel_t0_disp = selected["t0_disp"] if selected else "No cycle selected"
        sel_t1_disp = selected["t1_disp"] if selected else "-"
        sel_dur_s = selected["dur_s"] if selected else 0
        sel_dur_str = fmt_dur(sel_dur_s) if selected else "-"
        ranges_json = json.dumps(all_ranges)

        body = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<title>Admin &mdash; Live Balance</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500;600;700&family=Fira+Sans:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  :root {{
    --bg:#f8fafc; --bg-2:#f1f5f9; --card:#ffffff; --ink:#0f172a; --ink-2:#334155; --muted:#64748b;
    --line:#e2e8f0; --line-2:#cbd5e1; --soft:#f1f5f9;
    --accent:#1d4ed8; --accent-h:#1e40af; --accent-soft:#dbeafe; --accent-txt:#1e3a8a;
    --ok:#15803d; --ok-soft:#dcfce7; --ok-ring:#86efac;
    --warn:#b45309; --warn-soft:#fef3c7; --warn-ring:#fcd34d;
    --err:#dc2626; --err-soft:#fee2e2; --err-ring:#fca5a5;
    --focus:#1d4ed8; --focus-ring:rgba(29,78,216,.35);
    --font-sans:'Fira Sans',system-ui,'Segoe UI',sans-serif;
    --font-mono:'Fira Code',ui-monospace,Consolas,monospace;
    --shadow-xs:0 1px 2px rgba(15,23,42,.06); --shadow-sm:0 1px 3px rgba(15,23,42,.08);
  }}
  @media (prefers-color-scheme:dark) {{
    :root {{
      --bg:#0f172a; --bg-2:#1e293b; --card:#1e293b; --ink:#f8fafc; --ink-2:#e2e8f0; --muted:#94a3b8;
      --line:#334155; --line-2:#475569; --soft:#162032;
      --accent:#3b82f6; --accent-h:#60a5fa; --accent-soft:#1e3a5f; --accent-txt:#93c5fd;
      --ok:#4ade80; --ok-soft:#14532d; --ok-ring:#166534;
      --warn:#fbbf24; --warn-soft:#451a03; --warn-ring:#92400e;
      --err:#f87171; --err-soft:#450a0a; --err-ring:#991b1b;
      --focus:#3b82f6; --focus-ring:rgba(59,130,246,.4);
      --shadow-xs:0 1px 2px rgba(0,0,0,.3); --shadow-sm:0 1px 3px rgba(0,0,0,.35);
    }}
  }}
  *,*::before,*::after {{ box-sizing:border-box; margin:0; padding:0 }}
  body {{ font-family:var(--font-sans); font-size:14.5px; line-height:1.5; background:var(--bg); color:var(--ink) }}
  :focus-visible {{ outline:2px solid var(--focus); outline-offset:2px; border-radius:6px }}
  [hidden] {{ display:none !important }}
  .wrap {{ max-width:1440px; margin:auto; padding:0 20px 28px }}
  .app-header {{ display:flex; flex-wrap:wrap; gap:14px; align-items:center; justify-content:space-between;
                 padding:16px 0 14px; border-bottom:1px solid var(--line) }}
  .brand {{ display:flex; align-items:center; gap:12px }}
  .brand-icon {{ width:36px; height:36px; border-radius:10px; background:var(--accent); display:flex;
                 align-items:center; justify-content:center; color:#fff; flex-shrink:0 }}
  .brand-icon svg {{ width:20px; height:20px; fill:none; stroke:#fff; stroke-width:2; stroke-linecap:round; stroke-linejoin:round }}
  h1 {{ font-size:17px; font-weight:700; line-height:1.2 }}
  .sub {{ font-size:12.5px; color:var(--muted); font-family:var(--font-mono) }}
  .hdr-actions {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center }}
  .btn-link, .btn-out {{
    display:inline-flex; align-items:center; gap:6px; padding:7px 13px; border-radius:8px;
    border:1px solid var(--line); background:var(--card); color:var(--ink-2);
    font:inherit; font-size:13px; font-weight:600; text-decoration:none; cursor:pointer;
    transition:background 140ms, border-color 140ms;
  }}
  .btn-link:hover, .btn-out:hover {{ background:var(--soft); border-color:var(--line-2); color:var(--ink) }}
  .tabs-bar {{ display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; margin-top:14px }}
  .tabs {{ display:inline-flex; gap:2px; padding:3px; background:var(--bg-2); border:1px solid var(--line); border-radius:10px }}
  .tabs a {{ display:flex; align-items:center; gap:6px; padding:6px 14px; border-radius:6px; color:var(--ink-2);
             text-decoration:none; font-weight:600; font-size:13.5px }}
  .tabs a small {{ font-family:var(--font-mono); font-size:11px; color:var(--muted); background:var(--line);
                   padding:1px 6px; border-radius:999px }}
  .tabs a:hover {{ background:var(--card); color:var(--ink) }}
  .tabs a[aria-current] {{ background:var(--accent); color:#fff }}
  .tabs a[aria-current] small {{ background:rgba(255,255,255,.2); color:rgba(255,255,255,.92) }}
  .search {{ padding:8px 12px; font-size:14px; font-family:var(--font-sans); border:1px solid var(--line);
             border-radius:10px; background:var(--card); color:var(--ink); width:230px }}
  .search:focus {{ border-color:var(--accent); box-shadow:0 0 0 3px var(--focus-ring); outline:none }}
  .banner {{ display:flex; align-items:center; gap:10px; margin-top:14px; padding:11px 16px; border-radius:10px;
             border:1px solid var(--err-ring); background:var(--err-soft); color:var(--err); font-weight:600; font-size:14px }}
  .banner.ok {{ border-color:var(--ok-ring); background:var(--ok-soft); color:var(--ok) }}
  main {{ display:grid; grid-template-columns:360px minmax(0,1fr); gap:20px; margin-top:18px; align-items:start }}
  @media (max-width:960px) {{ main {{ grid-template-columns:1fr }} }}
  .editor {{ position:sticky; top:16px; background:var(--card); border:1px solid var(--line); border-radius:14px;
             padding:18px; box-shadow:var(--shadow-sm); display:grid; gap:14px }}
  @media (max-width:960px) {{ .editor {{ position:static }} }}
  .editor h2 {{ font-size:15px; font-weight:700 }}
  .ed-target {{ display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:8px;
                padding:10px 12px; border-radius:10px; background:var(--bg-2); border:1px solid var(--line) }}
  .ed-batch {{ font-family:var(--font-mono); font-weight:700; font-size:15px }}
  .kv {{ display:grid; gap:6px; font-size:13px }}
  .kv-row {{ display:flex; justify-content:space-between; gap:8px }}
  .kv-row span:first-child {{ color:var(--muted) }}
  .mono {{ font-family:var(--font-mono); font-variant-numeric:tabular-nums }}
  .muted {{ color:var(--muted) }}
  .field label {{ display:block; font-size:12px; font-weight:600; color:var(--muted); text-transform:uppercase;
                  letter-spacing:.05em; margin-bottom:6px }}
  .field input[type=datetime-local] {{
    width:100%; padding:9px 11px; font-size:14px; font-family:var(--font-mono);
    border:1px solid var(--line); border-radius:10px; background:var(--bg); color:var(--ink);
  }}
  .field input:focus {{ border-color:var(--accent); box-shadow:0 0 0 3px var(--focus-ring); outline:none }}
  .hint {{ font-size:12px; color:var(--muted); margin-top:5px }}
  .preview {{ padding:11px 12px; border-radius:10px; background:var(--accent-soft); border:1px solid color-mix(in srgb, var(--accent) 28%, transparent);
              font-size:12.5px; display:grid; gap:5px }}
  .preview.bad {{ background:var(--err-soft); border-color:var(--err-ring); color:var(--err) }}
  .preview-title {{ font-weight:700; font-size:12px; text-transform:uppercase; letter-spacing:.04em }}
  .btn-go {{ width:100%; padding:10px 16px; border-radius:10px; border:0; background:var(--accent); color:#fff;
             font:inherit; font-size:14px; font-weight:600; cursor:pointer; transition:background 140ms }}
  .btn-go:hover:not(:disabled) {{ background:var(--accent-h) }}
  .btn-go:disabled {{ background:var(--line); color:var(--muted); cursor:not-allowed }}
  .list {{ display:grid; gap:14px }}
  .bcard {{ background:var(--card); border:1px solid var(--line); border-radius:14px; overflow:hidden; box-shadow:var(--shadow-xs) }}
  .bhead {{ display:flex; align-items:center; justify-content:space-between; padding:12px 16px;
            background:var(--bg-2); border-bottom:1px solid var(--line) }}
  .bno {{ font-family:var(--font-mono); font-weight:700; font-size:16px; letter-spacing:.04em }}
  .meta {{ font-family:var(--font-mono); font-size:12px; color:var(--muted) }}
  .tbl-wrap {{ overflow-x:auto }}
  table {{ width:100%; border-collapse:collapse; font-size:13px }}
  th {{ text-align:left; font-size:11.5px; font-weight:600; color:var(--muted); text-transform:uppercase;
        letter-spacing:.04em; padding:8px 14px; border-bottom:1px solid var(--line) }}
  td {{ padding:9px 14px; border-top:1px solid var(--soft); white-space:nowrap }}
  tr.cyc-row:hover td {{ background:var(--soft) }}
  tr.cyc-row.sel td {{ background:var(--accent-soft) }}
  .c-no {{ font-weight:600 }}
  .c-act {{ text-align:right }}
  .chip {{ display:inline-flex; align-items:center; gap:5px; padding:2px 9px; border-radius:999px;
           font-size:12px; font-weight:600; font-family:var(--font-mono) }}
  .chip.ok {{ background:var(--ok-soft); color:var(--ok); border:1px solid var(--ok-ring) }}
  .chip.bad {{ background:var(--err-soft); color:var(--err); border:1px solid var(--err-ring) }}
  .chip.live {{ background:var(--accent-soft); color:var(--accent-txt) }}
  .btn-sm {{ padding:5px 11px; border-radius:7px; border:1px solid var(--line); background:var(--card);
             color:var(--ink-2); font:inherit; font-size:12.5px; font-weight:600; cursor:pointer }}
  .btn-sm:hover:not(:disabled) {{ background:var(--accent); border-color:var(--accent); color:#fff }}
  .btn-sm:disabled {{ opacity:.5; cursor:not-allowed }}
  .empty {{ padding:28px; text-align:center; color:var(--muted); background:var(--card); border:1px dashed var(--line); border-radius:14px }}
</style></head>
<body><div class="wrap">
<header class="app-header">
  <div class="brand">
    <div class="brand-icon" aria-hidden="true">
      <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
    </div>
    <div>
      <h1>Admin &middot; Cycle Timespan</h1>
      <p class="sub">{esc(scale.name)} balance &mdash; {esc(scale.balance_id)}</p>
    </div>
  </div>
  <div class="hdr-actions">
    <a class="btn-link" href="/?b={esc(scale.key)}">&larr; Batch Reports</a>
    <form method="post" action="{esc(ADMIN_PATH)}"><input type="hidden" name="action" value="logout">
      <button class="btn-out" type="submit">Log out</button></form>
  </div>
</header>

<div class="tabs-bar">
  {tabs}
  <input class="search" type="search" placeholder="Filter batch&hellip;" aria-label="Filter batch number" autocomplete="off">
</div>

{banner}

<main>
  <aside class="editor" aria-label="Shift cycle timespan">
    <h2>Shift Cycle Timespan</h2>
    <div class="ed-target">
      <span class="ed-batch" id="ed-title">{esc(sel_batch_v + " · Cycle " + sel_cycle_v) if selected else "Select a cycle"}</span>
      <span class="chip ok" id="ed-count">{esc(sel_count_v)}</span>
    </div>
    <div class="kv">
      <div class="kv-row"><span>Current 1st tablet</span><span class="mono" id="ed-t0">{esc(sel_t0_disp)}</span></div>
      <div class="kv-row"><span>Current last tablet</span><span class="mono" id="ed-t1">{esc(sel_t1_disp)}</span></div>
      <div class="kv-row"><span>Duration</span><span class="mono" id="ed-dur">{esc(sel_dur_str)}</span></div>
    </div>
    <form method="post" action="{esc(ADMIN_PATH)}" id="shift-form">
      <input type="hidden" name="action" value="shift">
      <input type="hidden" name="b" value="{esc(scale.key)}">
      <input type="hidden" name="batch" id="f-batch" value="{esc(sel_batch_v)}">
      <input type="hidden" name="cid" id="f-cid" value="{esc(sel_cid_v)}">
      <div class="field">
        <label for="new-start">New 1st tablet date &amp; time</label>
        <input id="new-start" type="datetime-local" name="new_start" step="1" value="{esc(sel_t0_local)}" {"disabled" if not selected else ""} required>
        <p class="hint">All remaining tablets and presses in this cycle move forward or backward by the exact same offset.</p>
      </div>
      <div class="preview" id="ed-prev" style="margin-top:12px" hidden>
        <div class="preview-title" id="prev-title">Preview</div>
        <div class="kv-row"><span>Shift offset</span><span class="mono" id="prev-delta">&ndash;</span></div>
        <div class="kv-row"><span>New 1st tablet</span><span class="mono" id="prev-t0">&ndash;</span></div>
        <div class="kv-row"><span>New last tablet</span><span class="mono" id="prev-t1">&ndash;</span></div>
        <div id="prev-warn" style="font-weight:600;margin-top:2px"></div>
      </div>
      <button class="btn-go" type="submit" id="shift-go" style="margin-top:14px" {"disabled" if not selected else ""}>Apply time shift</button>
    </form>
  </aside>

  <section class="list" aria-label="Batches">
    {"".join(batch_blocks) if batch_blocks else '<div class="empty">No batch cycles recorded on this balance yet.</div>'}
  </section>
</main>
</div>

<script>
const RANGES = {ranges_json};
const inp = document.getElementById('new-start'), go = document.getElementById('shift-go');
const fBatch = document.getElementById('f-batch'), fCid = document.getElementById('f-cid');
const edTitle = document.getElementById('ed-title'), edCount = document.getElementById('ed-count');
const edT0 = document.getElementById('ed-t0'), edT1 = document.getElementById('ed-t1'), edDur = document.getElementById('ed-dur');
const prev = document.getElementById('ed-prev'), prevTitle = document.getElementById('prev-title');
const prevDelta = document.getElementById('prev-delta'), prevT0 = document.getElementById('prev-t0'), prevT1 = document.getElementById('prev-t1');
const prevWarn = document.getElementById('prev-warn');

let curOrigLocal = {json.dumps(sel_t0_local)};
let curDurSec = {sel_dur_s};

function parseLocal(v) {{
  if (!v) return null;
  const d = new Date(v.length === 16 ? v + ':00' : v);
  return isNaN(d.getTime()) ? null : d;
}}
function fmtDate(d) {{
  const p = n => String(n).padStart(2, '0');
  return `${{p(d.getDate())}}-${{p(d.getMonth()+1)}}-${{d.getFullYear()}} ${{p(d.getHours())}}:${{p(d.getMinutes())}}:${{p(d.getSeconds())}}`;
}}
function fmtDelta(sec) {{
  const sign = sec < 0 ? '-' : '+';
  let a = Math.abs(Math.round(sec));
  const d = Math.floor(a / 86400); a %= 86400;
  const h = Math.floor(a / 3600); a %= 3600;
  const m = Math.floor(a / 60); const s = a % 60;
  const parts = [];
  if (d) parts.push(d + 'd');
  if (h || d) parts.push(h + 'h');
  if (m || h || d) parts.push(m + 'm');
  parts.push(s + 's');
  return sign + parts.join(' ');
}}
function updatePreview() {{
  const orig = parseLocal(curOrigLocal), next = parseLocal(inp.value);
  if (!orig || !next || !fCid.value) {{ prev.hidden = true; go.disabled = true; return; }}
  const diffSec = Math.round((next.getTime() - orig.getTime()) / 1000);
  if (diffSec === 0) {{ prev.hidden = true; go.disabled = true; return; }}
  const endD = new Date(next.getTime() + curDurSec * 1000);
  const sMin = Math.floor(next.getTime() / 1000), sMax = Math.floor(endD.getTime() / 1000);
  const hit = RANGES.find(r => !(r.batch === fBatch.value && r.cid === fCid.value) && sMin - 5 <= r.max_s && sMax + 5 >= r.min_s);
  prev.hidden = false;
  prevDelta.textContent = fmtDelta(diffSec);
  prevT0.textContent = fmtDate(next);
  prevT1.textContent = fmtDate(endD);
  if (hit) {{
    prev.classList.add('bad');
    prevTitle.textContent = 'Overlap conflict';
    prevWarn.textContent = hit.cycle ? `Overlaps ${{hit.batch}} Cycle ${{hit.cycle}}` : 'Overlaps a not-counted cycle';
    go.disabled = true;
  }} else {{
    prev.classList.remove('bad');
    prevTitle.textContent = 'Shifted timespan preview';
    prevWarn.textContent = '';
    go.disabled = false;
  }}
}}
inp.addEventListener('input', updatePreview);
document.querySelectorAll('.pick-cyc').forEach(btn => btn.addEventListener('click', () => {{
  document.querySelectorAll('.cyc-row.sel').forEach(r => r.classList.remove('sel'));
  btn.closest('.cyc-row').classList.add('sel');
  fBatch.value = btn.dataset.batch;
  fCid.value = btn.dataset.cid;
  curOrigLocal = btn.dataset.t0;
  curDurSec = +btn.dataset.dur;
  edTitle.textContent = `${{btn.dataset.batch}} · Cycle ${{btn.dataset.cycle}}`;
  edCount.textContent = btn.dataset.count;
  edT0.textContent = btn.dataset.t0d;
  edT1.textContent = btn.dataset.t1d;
  edDur.textContent = btn.dataset.durs;
  inp.disabled = false;
  inp.value = curOrigLocal;
  updatePreview();
  inp.focus();
}}));
const search = document.querySelector('.search');
search.addEventListener('input', () => {{
  const q = search.value.trim().toUpperCase();
  document.querySelectorAll('.bcard').forEach(c => {{
    c.hidden = q && !c.dataset.key.toUpperCase().includes(q);
  }});
}});
updatePreview();
</script>
</body></html>""".encode()
        self._send(body, "text/html; charset=utf-8", extra={"X-Robots-Tag": "noindex, nofollow"})

    def do_GET(self):
        importlib.reload(report)
        url = urlparse(self.path)
        q = parse_qs(url.query)
        scale = scale_of(q)
        if url.path == "/":
            msg, ok = (q["done"][0], True) if "done" in q else (q.get("err", [""])[0], False)
            return self._send(render(scale, msg[:300], ok).encode(), "text/html; charset=utf-8")
        if url.path == "/live.jpg":
            try:
                return self._send(read_live(scale.live_dir / "live.jpg"), "image/jpeg")
            except OSError:
                return self._send(b"no live picture", "text/plain", 404)
        if url.path == "/status.json":
            return self._send(json.dumps(live_status(scale)).encode(), "application/json")
        if ADMIN_PATH and url.path == ADMIN_PATH:
            if _admin_key_ok(q.get("k", [""])[0]):
                self.send_response(303)
                self.send_header("Location", ADMIN_PATH)
                self.send_header("Set-Cookie", f"{ADMIN_COOKIE}={_admin_token()}; Path={ADMIN_PATH}; HttpOnly; SameSite=Strict")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            if _admin_authed(self):
                msg, ok = (q["done"][0], True) if "done" in q else (q.get("err", [""])[0], False)
                return self._admin_page(scale, msg[:300], ok, q.get("batch", [""])[0], q.get("cid", [""])[0])
            return self._not_found()
        if url.path != "/pdf":
            return self._not_found()
        key = q.get("batch", [""])[0]
        product = _products.get(key) or q.get("product", [""])[0].strip()[:60]
        rows = report.batches(scale.press_csv).get(key)
        if not rows:
            return self._send(b"unknown batch", "text/plain", 404)
        reps = report.build_cycles(key, rows)
        wanted = {c for c in q.get("cycle", []) if c.isdigit()}
        reps = [r for r in reps if str(r.cycle) in wanted]
        if not reps:
            return self._send(render(scale, "Tick at least one cycle, then Make PDF.").encode(),
                              "text/html; charset=utf-8", 400)
        start = q.get("start", ["1"])[0]
        start = int(start) if start.isdigit() and 1 <= int(start) <= report.START_POSITIONS else 1
        name = re.sub(r"[^A-Za-z0-9-]+", "_", key)  # also keeps the path inside REPORT_DIR
        cycles = "-".join(str(r.cycle) for r in reps)
        out = report.write_pdf(reps, REPORT_DIR / f"batch_{name}{scale.suffix}_cycle_{cycles}.pdf",
                               scale.balance_id, product, start)
        _, nxt = report.place([report.block_mm(r) for r in reps], start)
        save_print({"balance": scale.key, "batch": key, "cycles": [report.cycle_id(r) for r in reps], "numbers": [r.cycle for r in reps],
                    "start": start, "next": nxt, "product": product,
                    "time": datetime.now().isoformat(timespec="seconds"), "file": out.name})
        log.info("PDF %s (%s) cycles %s at position %d -> %s", key, scale.name, cycles, start, out)
        self._send(out.read_bytes(), "application/pdf",
                   extra={"Content-Disposition": f'inline; filename="{out.name}"'})

    def do_POST(self):
        importlib.reload(report)
        path = urlparse(self.path).path
        if ADMIN_PATH and path == ADMIN_PATH:
            if not _admin_authed(self):
                return self._not_found()
            length = min(int(self.headers.get("Content-Length") or 0), 10_000)
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8")).items()}
            action = form.get("action", "")
            if action == "logout":
                self.send_response(303)
                self.send_header("Location", "/")
                self.send_header("Set-Cookie", f"{ADMIN_COOKIE}=; Path={ADMIN_PATH}; Max-Age=0; HttpOnly; SameSite=Strict")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            scale = scale_of(form)
            if action == "shift":
                batch = form.get("batch", "")
                cid = form.get("cid", "")
                raw_dt = form.get("new_start", "").strip()
                redir = {"b": scale.key, "batch": batch, "cid": cid}
                try:
                    new_dt = datetime.fromisoformat(raw_dt)
                    reps = report.build_cycles(batch, report.batches(scale.press_csv).get(batch, []))
                    rep = next((r for r in reps if report.cycle_id(r) == cid), None)
                    if rep is None:
                        raise ValueError("Cycle not found (already modified or deleted?).")
                    if (not rep.complete and rep is reps[-1]
                            and (datetime.now() - rep.tablets[-1].time).total_seconds() < IN_PROGRESS_SEC):
                        raise ValueError(f"Cycle {rep.cycle} of {batch} is still being weighed.")
                    new_cid, n_rows = report.shift_cycle_time(scale.press_csv, batch, cid, new_dt)
                    if n_rows:
                        _rewrite_prints_cid(scale, batch, cid, new_cid)
                        log.info("SHIFTED %s (%s) cycle %d: %s -> %s (%d rows) from %s",
                                 batch, scale.name, rep.cycle, cid, new_cid, n_rows, self.client_address[0])
                        redir["cid"] = new_cid
                        redir["done"] = (f"Shifted {batch} Cycle {rep.cycle} to start at "
                                         f"{new_dt:%d-%m-%Y %H:%M:%S} ({n_rows} rows updated).")
                    else:
                        redir["done"] = "No change: start time is identical."
                except (ValueError, RuntimeError) as e:
                    redir["err"] = str(e)
                self.send_response(303)
                self.send_header("Location", f"{ADMIN_PATH}?{urlencode(redir)}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
            return self._admin_page(scale, "Unknown admin action.", ok=False)
        if path != "/delete":
            return self._not_found()
        length = min(int(self.headers.get("Content-Length") or 0), 100_000)
        qs = parse_qs(self.rfile.read(length).decode("utf-8"))
        form = {k: v[0] for k, v in qs.items()}
        cids = [c for c in qs.get("cid", []) if c]
        batch, cid, scale = form.get("batch", ""), (cids[0] if cids else ""), scale_of(form)
        result = {"err": "Not deleted: type delete to confirm."}
        if form.get("confirm", "").strip().lower() == "delete":  # checked here too, not only in the browser
            err, done_msg, log_label = None, "", ""
            if batch:
                reps = report.build_cycles(batch, report.batches(scale.press_csv).get(batch, []))
                rep = next((r for r in reps if report.cycle_id(r) == cid), None)
                if rep is None:
                    err = "Not deleted: that cycle is no longer in the log (already deleted?)."
                elif (not rep.complete and rep is reps[-1]
                      and (datetime.now() - rep.tablets[-1].time).total_seconds() < IN_PROGRESS_SEC):
                    err = f"Not deleted: cycle {rep.cycle} of {batch} is still being weighed."
                else:
                    try:
                        moved = report.delete_cycle(scale.press_csv, batch, cid, scale.deleted_csv,
                                                    self.client_address[0])
                    except RuntimeError as e:
                        moved, err = 0, f"Not deleted: {e}."
                    if moved:
                        log_label = f"{batch} ({scale.name}) cycle {rep.cycle}"
                        done_msg = (f"Deleted cycle {rep.cycle} of {batch} ({moved} presses moved to "
                                    f"data/{scale.deleted_csv.name}). The cycles after it are renumbered.")
            else:
                uncounted = report.split_log(scale.press_csv)[1]
                by_cid = {c[0]["press_time"]: c for c in uncounted if c}
                now = datetime.now()
                matched = [by_cid[c] for c in dict.fromkeys(cids) if c in by_cid]
                ready = [c for c in matched
                         if (now - datetime.fromisoformat(c[-1]["press_time"])).total_seconds() >= IN_PROGRESS_SEC]
                if not matched:
                    err = "Not deleted: selected cycle(s) are no longer in the log (already deleted?)."
                elif not ready:
                    err = "Not deleted: selected cycle is still being weighed."
                else:
                    ready_cids = [c[0]["press_time"] for c in ready]
                    try:
                        n_cyc, moved = report.delete_uncounted_cycles(
                            scale.press_csv, ready_cids, scale.deleted_csv, self.client_address[0]
                        )
                    except RuntimeError as e:
                        n_cyc, moved, err = 0, 0, f"Not deleted: {e}."
                    if moved:
                        log_label = f"{n_cyc} uncounted ({scale.name})"
                        done_msg = (f"Deleted not-counted cycle ({moved} presses moved to data/{scale.deleted_csv.name})."
                                    if n_cyc == 1 else
                                    f"Deleted {n_cyc} not-counted cycles ({moved} presses moved to data/{scale.deleted_csv.name}).")
                        cid = ",".join(ready_cids[:3]) + ("..." if len(ready_cids) > 3 else "")
            if err:
                result = {"err": err}
            elif done_msg:
                log.info("DELETED %s (%s, %d presses) from %s", log_label, cid, moved, self.client_address[0])
                result = {"done": done_msg}
            else:
                result = {"err": "Not deleted: selected cycle(s) are no longer in the log."}
        # back to the page: a refresh there cannot repeat the delete
        self.send_response(303)
        self.send_header("Location", "/?" + urlencode({"b": scale.key, **result}))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, fmt, *args):  # keep HTTP noise out of the console
        pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    threading.Thread(target=watch_products, daemon=True, name="product-names").start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    log.info("Batch reports: http://localhost:%d/  (Ctrl+C to stop)", PORT)
    for u in lan_urls():
        log.info("  on the network: %s", u)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
