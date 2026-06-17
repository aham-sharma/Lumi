"""BookMyShow v5 - HTTP discovery + direct booking URL + vision-guided seat selection."""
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
if not API_KEY:
    print('ERROR: no GEMINI_API_KEY'); sys.exit(1)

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
print('BookMyShow Booking v5 - Smart Discovery')
print('Target: any movie | Indirapuram NCR | 26 Apr | ~3PM | 1 seat')
print('-'*55)

# PHASE 1: HTTP DISCOVERY
print('\n[Phase 1] Scraping NCR pages to find movie candidates...')
discovery_urls = [
    'https://in.bookmyshow.com/explore/home/national-capital-region-ncr',
    'https://in.bookmyshow.com/explore/movies-national-capital-region-ncr',
]

candidates = []
for url in discovery_urls:
    try:
        html = http(url)
        found = re.findall(r'/movies/[a-z0-9-]+/ET\d{6,}', html)
        for p in found:
            if p not in candidates:
                candidates.append(p)
        print(f'  {url.split("/")[-1]}: {len(found)} movie URLs')
    except Exception as e:
        print(f'  FAIL {url}: {e}')

print(f'  Total unique candidates: {len(candidates)}')

# PHASE 2: VERIFY CINEMA-BOOKABLE
print('\n[Phase 2] Checking which movies have cinema bookings...')
bookable = []
for path in candidates[:12]:
    full = 'https://in.bookmyshow.com' + path
    slug = path.split('/')[2]
    eid  = path.split('/')[3]
    try:
        html = http(full, timeout=12)
    except Exception as e:
        print(f'  [SKIP]   {slug:30s} fetch failed')
        continue

    low = html.lower()
    has_book   = 'book tickets' in low
    has_bturl  = '/buytickets/' in low
    is_stream  = ('rent online' in low) or ('buy online' in low)

    if (has_book or has_bturl) and not is_stream:
        bt_match = re.search(r'/buytickets/[a-zA-Z0-9-]+/[a-zA-Z0-9-]+/?[^"\'<> ]*', html)
        if bt_match:
            booking_url = 'https://in.bookmyshow.com' + bt_match.group(0)
        else:
            booking_url = f'https://in.bookmyshow.com/buytickets/{slug}/{eid}'
        bookable.append((slug, booking_url))
        print(f'  [BOOK]   {slug:30s} -> {booking_url[:65]}')
        if len(bookable) >= 5:
            break
    elif is_stream:
        print(f'  [STREAM] {slug:30s} (rent/buy only)')
    else:
        print(f'  [NONE]   {slug:30s} (no booking found)')
    time.sleep(0.4)

if not bookable:
    print('\n[FALLBACK] No bookable found via HTTP. Opening explore page.')
    booking_url = 'https://in.bookmyshow.com/explore/movies-national-capital-region-ncr'
    slug = 'unknown'
else:
    slug, booking_url = bookable[0]

print(f'\n[SELECTED MOVIE] {slug}')
print(f'[BOOKING URL]    {booking_url}')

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

# PHASE 3: AUTOMATION
step('Phase 3', f'Opening browser DIRECTLY to: {booking_url}')
webbrowser.open(booking_url)
wait(10, 'page load')
focus()

step('A', 'Confirming we landed on the showtime page')
log(vision('What movie is this and what page (showtime / movie detail / something else)? Are dates visible? Are showtimes visible?', 300))

step('B', 'Dismissing any popups (city/cinema selector)')
ok, msg = click('confirm or close button on a city/region popup if visible')
log(msg)
wait(2)

step('C', 'Selecting date: 26 April')
ok, msg = click('date tab/button labeled with 26 (Apr/April) - in the horizontal date selector at top')
log(msg)
if not ok:
    ok, msg = click('the number 26 in any visible date strip or calendar widget')
    log(msg)
wait(3); focus()

step('D', 'Listing what venues and times are visible')
log(vision('What cinema venues and showtimes are now visible? List Indirapuram-area venues. List times near 3 PM.', 400))

step('E', 'Selecting showtime nearest 3:00 PM, prefer Indirapuram venue')
ok, msg = click('showtime button labelled close to 3:00 PM or 15:00 - prefer a venue containing Indirapuram, Shipra, Wave, or Habitat')
log(msg)
if not ok:
    ok, msg = click('any clickable available showtime button - not greyed/disabled')
    log(msg)
wait(5, 'category popup or seat page'); focus()

step('F', 'After showtime selection')
log(vision('What is on screen? Is there a seat type/category popup? Or seat map? Or login form?', 250))

ok, msg = click('1 seat option or +1 quantity button in any popup')
log(f'category-pick: {msg}')
wait(1)
ok, msg = click('Select Seats or Proceed or Continue button if a popup is showing')
log(f'category-confirm: {msg}')
wait(3)

login = vision('Is a login or sign-in form/popup visible right now? YES or NO only.', 8)
log(f'login required: {login}')
if 'yes' in login.lower():
    print('\n' + '*'*55)
    print('* LOGIN REQUIRED -- log in NOW in the browser window.  *')
    print('* Script will wait 90 seconds, then continue.          *')
    print('*'*55)
    wait(90, 'your login')
    focus(); wait(3)

step('G', 'Selecting a single seat on the seat map')
ok, msg = click('one available seat - shown in green or light/white colour on the seat map (NOT grey/red/booked)')
log(msg)
if not ok:
    ok, msg = click('any clickable seat in the seat layout grid')
    log(msg)
wait(2)

step('H', 'Screen after seat picked')
log(vision('Is the seat selected (highlighted)? Is there a Pay button at the bottom showing the total amount?', 250))

step('I', 'Clicking Pay/Proceed/Continue (final action before payment screen)')
ok, msg = click('Pay button at the bottom showing total amount, OR Proceed/Continue button')
log(msg)
wait(5); focus()

step('J', 'FINAL CHECKOUT SCREEN')
log(vision('What is on screen now? Is this the payment / order summary page? Describe what you see.', 300))

print('\n' + '-'*55)
print('Jarvis reached checkout. Review and confirm payment yourself!')
print('-'*55)
