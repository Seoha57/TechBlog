"""네이버에 새 글·수정된 글 주소를 IndexNow로 알린다.

python3 _scripts/indexnow.py URL [URL ...]   # 지정한 글
python3 _scripts/indexnow.py --all           # sitemap.xml 전체

배포가 끝나 주소가 HTTP 200인 상태에서 실행한다. 키는 공개 파일이라 비밀이 아니다.
"""
import json
import re
import sys
import urllib.error
import urllib.request

BASE = "https://seoha57.github.io/TechBlog/"
KEY = "7f7ba1aebd9e0f5ad65daa44ab12ffd0"
ENDPOINT = "https://searchadvisor.naver.com/indexnow"


def fetch(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read().decode("utf-8")


def main(args):
    if not args:
        sys.exit(__doc__)
    urls = re.findall(r"<loc>([^<]+)</loc>", fetch(BASE + "sitemap.xml")) if args == ["--all"] else args
    bad = [u for u in urls if not u.startswith(BASE)]
    if bad or not urls:
        sys.exit(f"블로그 주소가 아니거나 비어 있음: {bad}")
    if fetch(f"{BASE}{KEY}.txt").strip() != KEY:
        sys.exit("라이브 키 파일이 KEY와 다름")
    body = {"host": "seoha57.github.io", "key": KEY, "keyLocation": f"{BASE}{KEY}.txt", "urlList": urls}
    req = urllib.request.Request(
        ENDPOINT, json.dumps(body).encode(), {"Content-Type": "application/json; charset=utf-8"}
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            print(f"IndexNow {r.status}: {len(urls)}개 전송")
    except urllib.error.HTTPError as e:
        sys.exit(f"IndexNow 실패 {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")


if __name__ == "__main__":
    main(sys.argv[1:])
