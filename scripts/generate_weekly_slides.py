import os
import json
import textwrap
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import feedparser
from PIL import Image, ImageDraw, ImageFont
from google import genai

KST = timezone(timedelta(hours=9))
WEEKLY_ROOT = "weekly"
os.makedirs(WEEKLY_ROOT, exist_ok=True)

RSS_FEEDS = [
    ("대구 부동산", "https://news.google.com/rss/search?q=대구+부동산+OR+대구+아파트+OR+대구+재개발&hl=ko&gl=KR&ceid=KR:ko"),
    ("상가·공장·경공매", "https://news.google.com/rss/search?q=부동산+경매+OR+공매+낙찰률+OR+상가+공장+매매&hl=ko&gl=KR&ceid=KR:ko"),
    ("부동산 정책·세제", "https://news.google.com/rss/search?q=국토부+부동산+OR+청약+OR+전월세+OR+취득세&hl=ko&gl=KR&ceid=KR:ko"),
    ("한국부동산원 시황", "https://news.google.com/rss/search?q=한국부동산원+매매+OR+전세+OR+입주전망지수&hl=ko&gl=KR&ceid=KR:ko"),
]


def get_weekly_range():
    """실행일 기준 지난주 토요일 00:00 ~ 이번 주 금요일 23:59 KST 및 주차 폴더명 계산"""
    now_kst = datetime.now(KST)
    days_since_friday = (now_kst.weekday() - 4) % 7
    if days_since_friday == 0 and now_kst.hour < 7:
        days_since_friday = 7
    end_friday = (now_kst - timedelta(days=days_since_friday)).replace(
        hour=23, minute=59, second=59, microsecond=0
    )
    start_saturday = (end_friday - timedelta(days=6)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    # 토요일(발행일) 기준 주차 계산
    publish_sat = end_friday + timedelta(seconds=1)
    week_num = (publish_sat.day - 1) // 7 + 1
    folder_name = f"{publish_sat.year}-{publish_sat.month:02d}-{week_num}w"
    issue_label = f"{publish_sat.year}년 {publish_sat.month}월 {week_num}주호 ({start_saturday.strftime('%m.%d')}~{end_friday.strftime('%m.%d')} · 11P)"
    return start_saturday, end_friday, folder_name, issue_label


def fetch_weekly_articles(start_dt, end_dt):
    """지정된 7일 범위(지난주 토 ~ 이번 주 금) 내 기사만 수집"""
    collected = []
    seen_titles = set()

    for category, url in RSS_FEEDS:
        feed = feedparser.parse(url)
        for entry in feed.entries:
            title = entry.get("title", "").split(" - ")[0].strip()
            if not title or title in seen_titles:
                continue

            pub_str = entry.get("published", "")
            try:
                pub_dt = parsedate_to_datetime(pub_str).astimezone(KST)
            except Exception:
                pub_dt = end_dt

            if start_dt <= pub_dt <= end_dt:
                seen_titles.add(title)
                collected.append({
                    "category": category,
                    "date": pub_dt.strftime("%Y-%m-%d"),
                    "title": title,
                    "source": entry.get("source", {}).get("title", "주요 언론"),
                })

    return collected[:35]


def generate_slide_content(articles, start_dt, end_dt, issue_label):
    """Gemini를 이용해 NotebookLM 슬라이드 스타일 10대 핵심 브리핑 JSON 생성"""
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    period_str = f"{start_dt.strftime('%Y.%m.%d')}(토) ~ {end_dt.strftime('%Y.%m.%d')}(금)"

    article_lines = "\n".join(
        [f"- [{a['category']} | {a['date']} | {a['source']}] {a['title']}" for a in articles]
    )

    prompt = f"""
당신은 대구 동구 거점 '해든 공인중개사사무소(대표 박문성)'의 주간 부동산 브리핑 수석 에디터입니다.
아래 수집된 뉴스({period_str}) 중 대구·경북 시황, 상가·공장·재개발, 경·공매, 부동산 정책·세제에 가장 중요한 10가지 핵심 이슈를 선별해 NotebookLM 프레젠테이션 슬라이드 원고로 작성하세요.

[수집 기사 목록]
{article_lines}

[작성 규칙]
1. 반드시 아래 JSON 스키마만 출력하세요(마크다운 코드블록 없이 순수 JSON).
2. 총 10개의 본문 슬라이드(slides 배열 길이 10)를 작성합니다.
3. 각 슬라이드는 'headline'(26자 이내 핵심 제목), 'category'(대구·경북 시황 / 경·공매 분석 / 정책·세제 / 시장 동향 중 택1), 'bullets'(3개 핵심 요약 문장, 각 52자 이내), 'checkpoint'(노란 전구 실전 체크포인트 1문장, 62자 이내), 'source'(출처 언론사 및 날짜)로 구성합니다.
4. 주관적 칼럼이나 과장 표현은 배제하고 실무자 관점의 객관적 수치와 현장 체크포인트를 담습니다.

{{
  "issue_title": "{issue_label.split(' (')[0]} 해든 주간 부동산 브리핑",
  "period": "{period_str}",
  "slides": [
    {{
      "no": "01",
      "category": "대구·경북 시황",
      "headline": "제목",
      "bullets": ["요약1", "요약2", "요약3"],
      "checkpoint": "실전 체크포인트 한 줄",
      "source": "출처 및 날짜"
    }}
  ]
}}
"""
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
    )
    raw = response.text.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    return json.loads(raw)


def load_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/nanum/NanumSquareRoundEB.ttf" if bold else "/usr/share/fonts/truetype/nanum/NanumSquareRoundR.ttf",
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf" if bold else "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc" if bold else "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def draw_wrapped_text(draw, text, x, y, font, fill, max_chars=40, line_spacing=14):
    lines = textwrap.wrap(text, width=max_chars)
    curr_y = y
    for line in lines:
        draw.text((x, curr_y), line, font=font, fill=fill)
        curr_y += font.size + line_spacing
    return curr_y


def render_slides(data, folder_name, issue_label):
    """1920x1080 16:9 와이드 슬라이드 PNG 파일 생성 (1.png ~ 11.png)"""
    out_dir = os.path.join(WEEKLY_ROOT, folder_name)
    os.makedirs(out_dir, exist_ok=True)

    W, H = 1920, 1080
    NAVY = (13, 27, 48)
    NAVY_LIGHT = (24, 46, 78)
    BLUE = (37, 99, 235)
    GOLD = (245, 184, 46)
    WHITE = (255, 255, 255)
    BG_LIGHT = (244, 247, 252)
    TEXT_DARK = (20, 30, 48)
    TEXT_MUTED = (95, 108, 128)
    TIP_BG = (255, 249, 230)

    f_badge = load_font(28, bold=True)
    f_cover_title = load_font(74, bold=True)
    f_cover_sub = load_font(36, bold=False)
    f_title = load_font(54, bold=True)
    f_bullet = load_font(36, bold=False)
    f_tip = load_font(32, bold=True)
    f_footer = load_font(24, bold=False)

    # 1. 표지 슬라이드 (1.png)
    cover = Image.new("RGB", (W, H), NAVY)
    cd = ImageDraw.Draw(cover)
    cd.rounded_rectangle([120, 140, 560, 205], radius=30, fill=BLUE)
    cd.text((155, 155), "HAEDEUN WEEKLY BRIEFING", font=f_badge, fill=WHITE)

    cd.text((120, 270), "해든 주간 부동산 브리핑", font=f_cover_title, fill=WHITE)
    cd.text((120, 375), data["issue_title"], font=load_font(48, bold=True), fill=GOLD)
    cd.text((120, 470), f"집계 기간: {data['period']} (주간 핵심 이슈 10선)", font=f_cover_sub, fill=(205, 218, 238))

    cd.rounded_rectangle([120, 740, 1800, 930], radius=24, fill=NAVY_LIGHT)
    cd.text((170, 785), "해든 공인중개사사무소 | 대구·경북 상가 · 공장 · 재개발 · 경·공매 권리분석 총괄", font=load_font(34, bold=True), fill=WHITE)
    cd.text((170, 850), "공식 홈페이지: https://haedeun114.co.kr   |   직통 상담: 010-2062-4600   |   유튜브: 박씨네 보험톡", font=load_font(28), fill=GOLD)

    cover.save(os.path.join(out_dir, "1.png"), "PNG")

    # 2. 본문 슬라이드 10장 (2.png ~ 11.png)
    for idx, item in enumerate(data["slides"][:10], start=2):
        img = Image.new("RGB", (W, H), BG_LIGHT)
        d = ImageDraw.Draw(img)

        d.rectangle([0, 0, W, 110], fill=NAVY)
        d.text((80, 35), f"해든 주간 부동산 브리핑  |  {data['period']}", font=load_font(28, bold=True), fill=WHITE)
        d.text((1680, 35), f"ISSUE {item['no']} / 10", font=load_font(28, bold=True), fill=GOLD)

        d.rounded_rectangle([80, 145, 184
