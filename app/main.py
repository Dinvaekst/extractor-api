from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import requests
from bs4 import BeautifulSoup
import re

app = FastAPI()


class ExtractRequest(BaseModel):
    url: str


def normalize_url(url: str):
    if not url.startswith("http"):
        return "https://" + url
    return url


def extract_emails(text):
    return list(set(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)))


def extract_phones(text):
    return list(set(re.findall(r"(?:\+?\d[\d\s\-]{6,}\d)", text)))


def extract_socials(soup):
    socials = {
        "instagram": None,
        "facebook": None,
        "linkedin": None
    }

    for a in soup.find_all("a", href=True):
        href = a["href"]

        if "instagram.com" in href and not socials["instagram"]:
            socials["instagram"] = href
        if "facebook.com" in href and not socials["facebook"]:
            socials["facebook"] = href
        if "linkedin.com" in href and not socials["linkedin"]:
            socials["linkedin"] = href

    return socials


@app.get("/")
def home():
    return {"status": "API is running"}


@app.post("/extract")
def extract(data: ExtractRequest):
    url = normalize_url(data.url)

    try:
        r = requests.get(url, timeout=10)
        r.raise_for_status()
    except Exception:
        raise HTTPException(status_code=400, detail="Could not fetch URL")

    soup = BeautifulSoup(r.text, "lxml")
    text = soup.get_text()

    title = soup.title.string.strip() if soup.title and soup.title.string else None

    description_tag = soup.find("meta", attrs={"name": "description"})
    description = description_tag["content"].strip() if description_tag and description_tag.get("content") else None

    emails = extract_emails(r.text)
    phones = extract_phones(text)
    socials = extract_socials(soup)

    return {
        "status": "success",
        "url": url,
        "title": title,
        "description": description,
        "emails": emails,
        "phones": phones,
        "socials": socials,
        "count": {
            "emails": len(emails),
            "phones": len(phones)
        }
    }
}
