import json
import sys
import time
from collections import defaultdict
from pathlib import Path
import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}

DEFAULT_TERMS = [
    'page.title:"slot gacor"',
    'page.title:"RTP Live"',
    'page.title:"link alternatif" AND page.title:"slot"',
    'page.title:"togel" AND page.title:"toto"',
    'page.title:"deposit qris"',
    'page.title:"deposit dana"',
    'page.title:"maxwin"',
    'page.title:"slot88"',
    'page.title:"slot777"',
    'page.title:"bandar togel"',
    'page.title:"toto macau"',
    'page.title:"pragmatic play"',
    'page.title:"mahjong ways"',
    'page.domain:*slot* AND page.country:ID',
    'page.domain:*toto* AND page.title:"login"',
    'page.domain:*togel* AND page.title:"resmi"',
]

SKIP_DOMAINS = {
    "google.com", "youtube.com", "facebook.com", "instagram.com", "twitter.com",
    "x.com", "tiktok.com", "github.com", "linktr.ee", "heylink.me", "blogspot.com",
    "wordpress.com", "medium.com", "reddit.com", "wikipedia.org", "kompas.com",
    "detik.com", "cnnindonesia.com", "liputan6.com", "tribunnews.com", "imphnen.dev",
    "cloudflare.com", "amazonaws.com", "pages.dev", "vercel.app", "netlify.app",
    "edgeone.dev", "web.app", "firebaseapp.com",
}
SKIP_TLDS = (".sch.id", ".ac.id", ".go.id", ".edu", ".gov", ".mil", ".or.id", ".br")


def load_excluded_domains() -> set:
    excluded = set()
    sub_root = Path("submissions")
    if sub_root.exists():
        for d in sub_root.iterdir():
            if d.is_dir():
                excluded.add(d.name.lower())
                c_p = d / "claims.json"
                if c_p.exists():
                    try:
                        c_obj = json.loads(c_p.read_text(encoding="utf-8"))
                        if c_obj.get("seed_domain"):
                            excluded.add(c_obj["seed_domain"].lower())
                        for cd in c_obj.get("cluster_claim", []):
                            excluded.add(cd.lower())
                    except Exception:
                        pass
    seen_p = Path("seen_domains.json")
    if seen_p.exists():
        try:
            excluded.update(x.lower() for x in json.loads(seen_p.read_text(encoding="utf-8")))
        except Exception:
            pass
    return excluded


def root_domain(host: str) -> str:
    host = (host or "").lower().strip().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "or", "ac", "go", "web", "my", "biz", "sch"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def search_urlscan(query: str, size: int = 100):
    url = "https://urlscan.io/api/v1/search/"
    try:
        r = requests.get(url, params={"q": query, "size": size}, headers=HEADERS, timeout=20)
        if r.status_code == 200:
            return r.json().get("results", [])
        print(f"[warn] urlscan {r.status_code} for {query}", file=sys.stderr)
    except Exception as e:
        print(f"[warn] urlscan err for {query}: {e}", file=sys.stderr)
    return []


def main(custom_queries=None, days=7):
    by_domain = {}
    by_ip = defaultdict(list)

    if custom_queries:
        queries = [f'page.title:"{q}" AND task.time:>now-{days}d' for q in custom_queries]
    else:
        queries = [f"{t} AND task.time:>now-{days}d" for t in DEFAULT_TERMS]

    excluded = load_excluded_domains()
    skipped_seen = 0
    for q in queries:
        results = search_urlscan(q, size=100)
        for item in results:
            page = item.get("page", {})
            task = item.get("task", {})
            dom = (page.get("domain") or "").lower().strip()
            if not dom or ":" in dom:
                continue
            rdom = root_domain(dom)
            if rdom in SKIP_DOMAINS or any(rdom.endswith("." + s) for s in SKIP_DOMAINS) or rdom.endswith(SKIP_TLDS):
                continue
            if rdom in excluded or dom in excluded:
                skipped_seen += 1
                continue
            status = page.get("status")
            if status and int(status) >= 400:
                continue
            title = (page.get("title") or "").strip()
            if "malaysia" in title.lower():
                continue
            ip = page.get("ip") or ""
            asn = page.get("asn") or ""
            asnname = page.get("asnname") or ""
            uuid = item.get("_id") or ""
            permalink = f"https://urlscan.io/result/{uuid}/" if uuid else ""
            screenshot = item.get("screenshot") or ""
            entry = {
                "domain": dom,
                "root_domain": rdom,
                "url": page.get("url") or task.get("url") or f"https://{dom}/",
                "title": title,
                "status": status,
                "ip": ip,
                "asn": asn,
                "asnname": asnname,
                "country": page.get("country") or "",
                "server": page.get("server") or "",
                "time": task.get("time") or "",
                "urlscan_id": uuid,
                "urlscan_permalink": permalink,
                "urlscan_screenshot": screenshot,
                "query": q,
            }
            if rdom not in by_domain:
                by_domain[rdom] = entry
                if ip:
                    by_ip[ip].append(rdom)
        time.sleep(0.35)

    out = {
        "total_unique_roots": len(by_domain),
        "candidates": list(by_domain.values()),
        "ip_clusters": {ip: doms for ip, doms in by_ip.items() if len(doms) >= 2},
    }
    with open("discovered_candidates.json", "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"Discovered {len(by_domain)} NEW unique candidate root domains (skipped {skipped_seen} already-seen/submitted), {len(out['ip_clusters'])} shared-IP groups.")
    for c in list(by_domain.values())[:20]:
        print(f" - {c['root_domain']:30s} | IP={c['ip']:15s} | {c['asn']:8s} | {c['title'][:60]}")


if __name__ == "__main__":
    main()
