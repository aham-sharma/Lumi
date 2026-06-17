"""BookMyShow v6 - HTTP discovery + try buytickets URLs directly (skip verification)."""
import urllib.request, re, time, sys, io, webbrowser, os
sys.stdout.reconfigure(encoding='utf-8')

import pyautogui
from PIL import Image
from pathlib import Path
from dotenv import load_dotenv
load_dotenv()

from google import genai
from google.genai import types

API_KEY = os.getenv('GEMINI_API_KEY', '')
client = genai.Client(api_key=API_KEY)
MODEL = 'gemini-2.5-flash'
SW, SH = pyautogui.size()
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.1

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
}

def http(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode('utf-8', errors='replace')

print('-'*55)
print('BookMyShow Booking v6 - Discovery + Try-Each Strategy')
print('Target: any movie | Indirapuram NCR | 26 Apr | ~3PM | 1 seat')
print('-'*55)

# PHASE 1: Discover movie URLs via HTTP
print('\n[Phase 1] Scraping NCR movies page...')
candidates = []
try:
    html = http('https://in.bookmyshow.com/explore/movies-national-capital-region-ncr')
    found = re.findall(r'/movies/([a-z0-9-]+)/(ET\d{6,})', html)
    seen = set()
    for slug, eid in found:
        key = (slug, eid)
        if key not in seen:
            seen.add(key)
            candidates.append((slug, eid))
    print(f'  Found {len(candidates)} unique movie candidates')
    for s, e in candidates[:8]:
        print(f'    - {s} ({e})')
except Exception as e:
    print(f'  FAILED: {e}')
    print('  Falling back to homepage navigation')
    candidates = []

# VISION HELPERS
def grab():
    img = pyautogui.screenshot()
    r = min(1280/img.width, 720/img.height, 1.0)
    if r < 1.0:
        img = img.resize((int(img.width*r), int(img.height*r)), Image.LANCZOS)
    buf = io.BytesIO(); img.save(buf, 'PNG')
    return buf.getvalue(), r

def get_text(r):
    if r.text: return r.text.strip()
    try:
        for p in r.candidates[0].content.parts:
            if getattr(p,'text',None): return p.text.strip()
    except Exception: pass
    return ''

def vision(prompt, tok=300):
    b,_ = grab()
    try:
        r = client.models.generate_content(model=MODEL,
            contents=[types.Content(role='user', parts=[
                types.Part.from_bytes(data=b, mime_type='image/png'),
                types.Part.from_text(text=prompt)])],
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=tok,
                thinking_config=types.ThinkingConfig(thinking_budget=0)))
        return get_text(r)
    except Exception as e: return f'err:{e}'

def click(desc):
    b, ratio = grab()
    try:
        r = client.models.generate_content(model=MODEL,
            contents=[types.Content(role='user', parts=[
                types.Part.from_bytes(data=b, mime_type='image/png'),
                types.Part.from_text(text=f'Find: {desc}. Reply ONLY x=NNN y=NNN or not found.')])],
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=50,
                thinking_config=types.ThinkingConfig(thinking_budget=0)))
        res = get_text(r)
    except Exception as e: return False, f'err:{e}'
    if not res or 'not found' in res.lower(): return False, f'not found: {desc}'
    m = re.search(r'x\s*=\s*(\d+)\s+y\s*=\s*(\d+)', res, re.I)
    if not m: return False, f'bad: {res!r}'
    x = max(1, min(int(int(m.group(1))/ratio), SW-1))
    y = max(1, min(int(int(m.group(2))/ratio), SH-1))
    pyautogui.click(x, y)
    return True, f'clicked ({x},{y})'

def focus():
    try:
        import pygetwindow as gw
        for t in ['BookMyShow','Chrome','Edge','Firefox']:
            ws = [w for w in gw.getAllWindows() if t.lower() in w.title.lower()]
            if ws: ws[0].activate(); time.sleep(0.5); return
    except Exception: pass

def wait(s, r=''):
    print(f'   wait {s}s{(" - "+r) if r else ""}'); sys.stdout.flush(); time.sleep(s)

def step(n, m): print(f'\n[{n}] {m}'); sys.stdout.flush()
def log(m): print(f'   -> {m}'); sys.stdout.flush()

# PHASE 2: Try each candidate's MOVIE PAGE (not buytickets, since some need a Book Tickets click)
# We'll open the movie page, vision-check if it's bookable (has Book Tickets), then click it
print('\n[Phase 2] Trying candidates in browser (looking for one with Book Tickets)...')

# Pick top 5 candidates to try
trial_candidates = candidates[:5]
if not trial_candidates:
    # Fallback: just open homepage
    trial_candidates = [('FALLBACK', 'NONE')]

success_movie = None
success_url = None
import subprocess

def close_extra_tabs():
    """Send Ctrl+W to close current tab."""
    pyautogui.hotkey('ctrl', 'w')
    time.sleep(0.6)

for idx, (slug, eid) in enumerate(trial_candidates):
    if slug == 'FALLBACK':
        url = 'https://in.bookmyshow.com/explore/movies-national-capital-region-ncr'
    else:
        url = f'https://in.bookmyshow.com/movies/{slug}/{eid}'

    step(f'Try-{idx+1}', f'Opening {slug}: {url}')
    webbrowser.open(url)
    wait(7, 'page load')
    focus()

    # Vision check: is this a cinema-bookable movie?
    check = vision(
        'Look at this BookMyShow page. Does it have a "Book Tickets" button (red button at top or bottom)? '
        'Reply ONLY one of: BOOK_TICKETS (cinema booking available), '
        'STREAM (only Rent/Buy options shown), or NEITHER.', 12)
    log(f'Page check: {check}')

    if 'BOOK_TICKETS' in check.upper():
        success_movie = slug
        success_url = url
        log(f'GOT IT! {slug} is cinema-bookable')
        break
    elif 'STREAM' in check.upper():
        log(f'{slug} is streaming-only, closing tab and trying next')
        close_extra_tabs()
        wait(1)
    else:
        log(f'{slug} unclear - closing tab, trying next')
        close_extra_tabs()
        wait(1)

if not success_movie:
    print('\nNo cinema-bookable movie found in candidates. Aborting.')
    sys.exit(1)

print(f'\n[USING] Movie: {success_movie}')
focus()

# PHASE 3: Click Book Tickets and continue with booking
step('A', 'Clicking Book Tickets button')
ok, msg = click('the red "Book Tickets" button - usually at the top right of the movie page or in a sticky bar')
log(msg)
if not ok:
    pyautogui.hotkey('ctrl', 'End'); wait(1)
    ok, msg = click('Book Tickets button (anywhere on the page)')
    log(msg)
wait(5, 'showtime page'); focus()

step('B', 'Confirming we are on the showtime page')
log(vision('Are showtimes and dates visible? What movie?', 250))

step('C', 'Selecting date: 26 April')
ok, msg = click('date "26 Apr" or just "26" - in the horizontal date strip at the top')
log(msg)
if not ok:
    ok, msg = click('any visible date showing the number 26')
    log(msg)
wait(3); focus()

step('D', 'Listing what is now visible')
log(vision('What venues and showtimes are visible? Mention any in Indirapuram, Shipra Mall, Wave, or Habitat.', 400))

step('E', 'Selecting showtime nearest 3:00 PM (prefer Indirapuram)')
ok, msg = click('a clickable showtime button labelled close to 3:00 PM or 3 PM - prefer one whose venue contains Indirapuram or Shipra Mall')
log(msg)
if not ok:
    ok, msg = click('any clickable available showtime button - not greyed/disabled')
    log(msg)
wait(5, 'category popup or seat page'); focus()

step('F', 'After showtime selection')
log(vision('What is on screen? Seat type popup, seat map, or login form?', 200))

# Handle seat category popup if any
ok, msg = click('any seat category like Classic or Recliner if a popup appeared')
log(f'cat-pick: {msg}')
wait(1)

# Handle quantity selector (default is usually 1 already)
ok, msg = click('Select Seats button or Pay or Proceed in any popup')
log(f'cat-confirm: {msg}')
wait(3); focus()

# Login check
login = vision('Is a sign-in or login form/popup currently visible? YES or NO only.', 8)
log(f'login required: {login}')
if 'yes' in login.lower():
    print('\n' + '*'*55)
    print('* LOGIN REQUIRED -- log in NOW in the browser.         *')
    print('* Waiting 90 seconds...                                *')
    print('*'*55)
    wait(90, 'your login')
    focus(); wait(3)

step('G', 'Selecting 1 seat')
ok, msg = click('one available seat in green or light/white colour on the seat map - any one')
log(msg)
if not ok:
    ok, msg = click('any clickable seat in the seat layout grid (not booked/grey)')
    log(msg)
wait(2)

step('H', 'After seat selection')
log(vision('Is a seat highlighted? Is there a Pay/Proceed button at the bottom showing total amount?', 200))

step('I', 'Clicking Pay/Proceed')
ok, msg = click('Pay button at the bottom showing total amount, OR Proceed button')
log(msg)
wait(5); focus()

step('J', 'FINAL CHECKOUT SCREEN')
log(vision('Describe the current screen. Is it the payment / order summary page?', 250))

print('\n' + '-'*55)
print('Jarvis reached checkout. Review and confirm payment yourself!')
print('-'*55)
