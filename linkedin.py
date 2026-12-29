"""Interactive sign-in and local profile reuse for authorized searches."""
import re
from datetime import datetime, timezone, timedelta
from urllib.parse import urlencode
from playwright.sync_api import sync_playwright

def collect(roles):
    result = {}
    with sync_playwright() as pw:
        browser = pw.chromium.launch_persistent_context('.browser', headless=False)
        page = browser.new_page()
        page.goto('https://www.linkedin.com/feed/')
        if '/feed' not in page.url:
            input('Sign in in the browser, complete any checks, then press Enter. ')
        for role in roles:
            query = urlencode(dict(keywords=role+' C2C',datePosted='"past-24h"',geoUrn='["103644278"]'))
            page.goto('https://www.linkedin.com/search/results/content/?'+query)
            cards = page.locator('div.feed-shared-update-v2')
            cards.first.wait_for(timeout=20000)
            for _ in range(6):
                page.mouse.wheel(0,900)
                page.wait_for_timeout(1000)
            for card in cards.all():
                more = card.get_by_text('…more',exact=True)
                if more.count() and more.first.is_visible():
                    more.first.click()
                body = card.locator('.update-components-text')
                if not body.count(): continue
                text = body.first.inner_text()
                age = re.search(r'\b(\d+)([hm])\b',card.inner_text())
                urn = card.get_attribute('data-urn')
                if not age or not urn: continue
                delta = timedelta(minutes=int(age[1])*(60 if age[2]=='h' else 1))
                if delta>=timedelta(days=1): continue
                if re.search(r'\b(india|canada|pune|noida|mexico|UK|toronto)\b',text,re.I): continue
                loc = re.search(r'\b(?:USA?|United States|Dallas|Austin|Seattle|New York|Chicago|Atlanta|Boston|San Francisco)\b',text.replace(' us ',' ')) 
                if not loc: continue
                author = card.locator('.update-components-actor__name')
                result[urn] = dict(id=urn,author_name=author.first.inner_text().splitlines()[0] if author.count() else 'Recruiter',
                    post_text=text,location=loc[0]+', US',posted_at=(datetime.now(timezone.utc)-delta).isoformat(),
                    url='https://www.linkedin.com/feed/update/'+urn+'/')
        browser.close()
    return list(result.values())
