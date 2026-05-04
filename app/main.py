from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import requests
from bs4 import BeautifulSoup
import re
from datetime import datetime
from collections import defaultdict
from urllib.parse import urljoin

app = FastAPI()

stats = {
    "total_requests": 0,
    "successful_extracts": 0,
    "failed_extracts": 0,
    "endpoint_usage": defaultdict(int),
    "errors": [],
    "recent_urls": [],
    "scores": [],
    "quality": {"high": 0, "medium": 0, "low": 0}
}


class ExtractRequest(BaseModel):
    url: str


def log_endpoint(endpoint: str):
    stats["total_requests"] += 1
    stats["endpoint_usage"][endpoint] += 1


def log_url(url: str):
    stats["recent_urls"].append({"time": datetime.now().isoformat(), "url": url})
    stats["recent_urls"] = stats["recent_urls"][-50:]


def log_success(score: int, quality: str):
    stats["successful_extracts"] += 1
    stats["scores"].append(score)
    stats["scores"] = stats["scores"][-100:]
    stats["quality"][quality] += 1


def log_error(endpoint: str, url: str, error: str):
    stats["failed_extracts"] += 1
    stats["errors"].append({
        "time": datetime.now().isoformat(),
        "endpoint": endpoint,
        "url": url,
        "error": error
    })
    stats["errors"] = stats["errors"][-50:]


def normalize_url(url: str):
    url = url.strip()

    if not url:
        raise ValueError("URL is empty")

    if "." not in url:
        raise ValueError("URL must contain a domain")

    if not url.startswith("http://") and not url.startswith("https://"):
        return "https://" + url

    return url


def fetch_page(url: str):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "da-DK,da;q=0.9,en;q=0.8"
    }

    response = requests.get(
        url,
        timeout=5,
        headers=headers,
        allow_redirects=True
    )

    response.raise_for_status()
    return response


def extract_emails(text):
    normal_emails = re.findall(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        text
    )

    mailto_emails = re.findall(
        r"mailto:([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})",
        text
    )

    hidden_text = text.lower()
    hidden_text = hidden_text.replace("[at]", "@")
    hidden_text = hidden_text.replace("(at)", "@")
    hidden_text = hidden_text.replace(" at ", "@")
    hidden_text = hidden_text.replace("[dot]", ".")
    hidden_text = hidden_text.replace("(dot)", ".")
    hidden_text = hidden_text.replace(" dot ", ".")

    hidden_emails = re.findall(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",
        hidden_text
    )

    all_emails = normal_emails + mailto_emails + hidden_emails

    blocked_words = [
        "example.com", "domain.com", "email.com", "test.com",
        "yourdomain.com", "noreply", "no-reply", "donotreply",
        "wordpress", "sentry", "wixpress"
    ]

    clean_emails = []

    for email in all_emails:
        email = email.lower().strip().replace("mailto:", "")

        if any(blocked in email for blocked in blocked_words):
            continue

        if email not in clean_emails:
            clean_emails.append(email)

    return clean_emails


def choose_best_email(emails):
    if not emails:
        return None

    best_keywords = ["info", "kontakt", "contact", "hello", "sales", "booking", "office"]
    bad_keywords = ["support", "admin", "webmaster", "privacy", "gdpr", "cookie", "noreply", "no-reply"]

    for email in emails:
        if any(word in email for word in best_keywords):
            return email

    for email in emails:
        if not any(word in email for word in bad_keywords):
            return email

    return emails[0]


def extract_phones(text):
    phones = re.findall(r"(?:\+?\d[\d\s\-().]{6,}\d)", text)
    clean_phones = []

    for phone in phones:
        phone = phone.strip()
        digits_only = re.sub(r"\D", "", phone)

        if len(digits_only) < 8 or len(digits_only) > 15:
            continue

        if phone not in clean_phones:
            clean_phones.append(phone)

    return clean_phones


def clean_social_url(url):
    return url.split("?")[0].strip().rstrip("/")


def extract_socials(soup):
    socials = {
        "instagram": [],
        "facebook": [],
        "linkedin": [],
        "tiktok": [],
        "youtube": []
    }

    bad_social_words = ["share", "sharer", "intent", "login", "plugins"]

    for a in soup.find_all("a", href=True):
        href = clean_social_url(a["href"])
        href_lower = href.lower()

        if any(bad in href_lower for bad in bad_social_words):
            continue

        if "instagram.com" in href_lower and href not in socials["instagram"]:
            socials["instagram"].append(href)

        elif "facebook.com" in href_lower and href not in socials["facebook"]:
            socials["facebook"].append(href)

        elif "linkedin.com" in href_lower and href not in socials["linkedin"]:
            socials["linkedin"].append(href)

        elif "tiktok.com" in href_lower and href not in socials["tiktok"]:
            socials["tiktok"].append(href)

        elif ("youtube.com" in href_lower or "youtu.be" in href_lower) and href not in socials["youtube"]:
            socials["youtube"].append(href)

    return socials


def merge_unique(list1, list2):
    result = list1.copy()

    for item in list2:
        if item not in result:
            result.append(item)

    return result


def find_contact_pages(base_url: str, soup):
    contact_keywords = [
        "contact", "kontakt", "about", "om-os", "om os",
        "kundeservice", "customer-service", "support",
        "help", "booking"
    ]

    contact_pages = []

    for a in soup.find_all("a", href=True):
        href = a["href"].lower()
        text = a.get_text(" ", strip=True).lower()

        if any(keyword in href or keyword in text for keyword in contact_keywords):
            full_url = urljoin(base_url, a["href"])

            if full_url not in contact_pages:
                contact_pages.append(full_url)

    return contact_pages[:3]


def calculate_score(best_email, phones, socials, description, title, scanned_pages):
    score = 0

    if best_email:
        score += 40
    if phones:
        score += 20
    if any(len(v) > 0 for v in socials.values()):
        score += 20
    if description:
        score += 10
    if title:
        score += 10
    if len(scanned_pages) > 1:
        score += 10

    return min(score, 100)


def get_quality(score):
    if score >= 80:
        return "high"
    if score >= 50:
        return "medium"
    return "low"


@app.get("/")
def home():
    log_endpoint("/")
    return {"status": "API is running", "message": "Lead extraction API"}


@app.get("/health")
def health():
    log_endpoint("/health")
    return {"status": "healthy", "time": datetime.now().isoformat()}


@app.get("/stats")
def get_stats():
    log_endpoint("/stats")

    total_finished = stats["successful_extracts"] + stats["failed_extracts"]

    success_rate = 0
    if total_finished > 0:
        success_rate = round((stats["successful_extracts"] / total_finished) * 100, 2)

    average_score = 0
    if stats["scores"]:
        average_score = round(sum(stats["scores"]) / len(stats["scores"]), 2)

    return {
        "total_requests": stats["total_requests"],
        "successful_extracts": stats["successful_extracts"],
        "failed_extracts": stats["failed_extracts"],
        "success_rate_percent": success_rate,
        "average_score": average_score,
        "quality_breakdown": stats["quality"],
        "endpoint_usage": dict(stats["endpoint_usage"]),
        "recent_urls": stats["recent_urls"][-20:],
        "recent_errors": stats["errors"][-10:]
    }


@app.post("/extract")
def extract(data: ExtractRequest):
    log_endpoint("/extract")

    try:
        url = normalize_url(data.url)
        log_url(url)

    except Exception:
        log_error("/extract", data.url, "Invalid URL")
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Invalid URL",
                "message": "Please enter a valid website, example: webbureau.dk"
            }
        )

    try:
        r = fetch_page(url)

    except requests.exceptions.Timeout:
        log_error("/extract", url, "Timeout")
        raise HTTPException(
            status_code=408,
            detail={
                "error": "Timeout",
                "message": "Website took too long to respond"
            }
        )

    except requests.exceptions.HTTPError:
        log_error("/extract", url, "HTTP error / blocked")
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Website blocked or returned an error",
                "message": "The website could not be scanned"
            }
        )

    except requests.exceptions.RequestException:
        log_error("/extract", url, "Fetch failed")
        raise HTTPException(
            status_code=400,
            detail={
                "error": "Fetch failed",
                "message": "Could not fetch this website"
            }
        )

    try:
        soup = BeautifulSoup(r.text, "lxml")
        text = soup.get_text(" ", strip=True)

        title = soup.title.string.strip() if soup.title and soup.title.string else None

        description_tag = soup.find("meta", attrs={"name": "description"})
        description = (
            description_tag["content"].strip()
            if description_tag and description_tag.get("content")
            else None
        )

        emails = extract_emails(r.text + " " + text)
        phones = extract_phones(text)
        socials = extract_socials(soup)

        scanned_pages = [url]
        contact_pages = find_contact_pages(url, soup)

        for page_url in contact_pages:
            if emails and phones:
                break

            try:
                page_response = fetch_page(page_url)
                page_soup = BeautifulSoup(page_response.text, "lxml")
                page_text = page_soup.get_text(" ", strip=True)

                emails = merge_unique(
                    emails,
                    extract_emails(page_response.text + " " + page_text)
                )

                phones = merge_unique(
                    phones,
                    extract_phones(page_text)
                )

                page_socials = extract_socials(page_soup)

                for key in socials:
                    socials[key] = merge_unique(socials[key], page_socials[key])

                scanned_pages.append(page_url)

            except Exception:
                continue

        best_email = choose_best_email(emails)
        score = calculate_score(best_email, phones, socials, description, title, scanned_pages)
        quality = get_quality(score)

        log_success(score, quality)

        return {
            "status": "success",
            "lead": {
                "primary_email": best_email,
                "phone": phones[0] if phones else None,
                "score": score,
                "quality": quality
            },
            "company": {
                "url": url,
                "title": title,
                "description": description
            },
            "data": {
                "emails": emails,
                "phones": phones,
                "socials": socials,
                "scanned_pages": scanned_pages
            },
            "count": {
                "emails": len(emails),
                "phones": len(phones),
                "socials_total": sum(len(v) for v in socials.values()),
                "scanned_pages": len(scanned_pages)
            }
        }

    except Exception:
        log_error("/extract", url, "Extraction failed")
        raise HTTPException(
            status_code=500,
            detail={
                "error": "Extraction failed",
                "message": "Could not extract lead data from this website"
            }
        )