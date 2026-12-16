import os
import json
import textwrap
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import feedparser
from PIL import Image, ImageDraw, ImageFont
from google import genai

KST = timezone(timedelta(hours=9))
OUTPUT_DIR = "weekly_slides"
os.makedirs(OUTPUT_DIR, exist_ok=True)

# 1. 주간 뉴스 수집 소스 (대구·경북 + 전국 부동산 + 경공매 + 정책)
RSS_FEEDS = [
    ("대구 부동산", "https://news.google.com/rss/search?q=대구+부동산+OR+대구+아파트+OR+대구+재개발&hl=ko&gl=KR&ceid=KR:ko"),
    ("상가·공장·경공매", "https://news.google.com/rss/search?q=부동산+경매+OR+공매+낙찰률+OR+상가+공장+매매&hl=ko&gl=KR&ceid=KR:ko"),
    ("부동산 정책·세제", "https://news.google.com/rss/search?q=국토부+부동산+OR+청약+OR+전월세+OR+취득세&hl=ko&gl=KR&ceid=KR:ko"),
    ("한국부동산원 시황", "https://news.google.com/rss/search?q=한국부동산원+매매+OR+전세+OR+입주전망지수&hl=ko&gl=KR&ceid=KR:ko"),
]


def get_weekly_range():
    """실행일(토요일 기준) 대비 지난주 토요일 00:00 ~ 이번 주 금요일 23:59 KST 계산"""
    now_kst = datetime.now(KST)
    # 토요일(weekday == 5) 기준으로 직전 금요일(어제)과 그 전주 토요일(7일 전) 계산
    days_since_friday = (now_kst.weekday() - 4) % 7
    if days_since_friday == 0 and now_kst.hour < 7:
        days_since_friday = 7
    end_friday = (now_kst - timedelta(days=days_since_friday)).replace(
        hour=23, minute=59, second=59, microsecond=0
    )
    start_saturday = (end_friday - timedelta(days=6)).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    return start_saturday, end_friday


def fetch_weekly_articles(start_dt, end_dt):
    """지정된 7일 범위 내 기사만 수집"""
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


def generate_slide_content(articles, start_dt, end_dt):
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
3. 각 슬라이드는 'headline'(28자 이내 핵심 제목), 'category'(대구·경북 시황 / 경·공매 분석 / 정책·세제 / 시장 동향 중 택1), 'bullets'(3개 핵심 요약 문장, 각 55자 이내), 'checkpoint'(노란 전구 실전 체크포인트 1문장, 65자 이내), 'source'(출처 언론사 및 날짜)로 구성합니다.
4. 주관적 칼럼이나 과장 표현은 배제하고 실무자 관점의 객관적 수치와 현장 체크포인트를 담습니다.

{{
  "issue_title": "2026년 12월 3주 차 해든 주간 부동산 브리핑",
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


def draw_wrapped_text(draw, text, x, y, font, fill, max_chars=38, line_spacing=14):
    lines = textwrap.wrap(text, width=max_chars)
    curr_y = y
    for line in lines:
        draw.text((x, curr_y), line, font=font, fill=fill)
        curr_y += font.size + line_spacing
    return curr_y


def render_slides(data):
    """1920x1080 16:9 와이드 슬라이드 PNG 파일 생성 (표지 1장 + 본문 10장)"""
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

    saved_files = []

    # 1. 표지 슬라이드 (slide_01.png)
    cover = Image.new("RGB", (W, H), NAVY)
    cd = ImageDraw.Draw(cover)
    cd.rounded_rectangle([120, 140, 560, 205], radius=30, fill=BLUE)
    cd.text((155, 155), "HAEDEUN WEEKLY BRIEFING", font=f_badge, fill=WHITE)

    cd.text((120, 270), "해든 주간 부동산 브리핑", font=f_cover_title, fill=WHITE)
    cd.text((120, 375), data["issue_title"], font=load_font(48, bold=True), fill=GOLD)
    cd.text((120, 470), f"집계 기간: {data['period']} (주간 핵심 이슈 10선)", font=f_cover_sub, fill=(205, 218, 238))

    # 하단 사무소 정보 박스
    cd.rounded_rectangle([120, 740, 1800, 930], radius=24, fill=NAVY_LIGHT)
    cd.text((170, 785), "해든 공인중개사사무소 | 대구·경북 상가 · 공장 · 재개발 · 경·공매 권리분석 총괄", font=load_font(34, bold=True), fill=WHITE)
    cd.text((170, 850), "공식 홈페이지: https://haedeun114.co.kr   |   직통 상담: 010-2062-4600   |   유튜브: 박씨네 보험톡", font=load_font(28), fill=GOLD)

    cover_path = os.path.join(OUTPUT_DIR, "slide_01.png")
    cover.save(cover_path, "PNG")
    saved_files.append("slide_01.png")

    # 2. 본문 슬라이드 10장 (slide_02.png ~ slide_11.png)
    for idx, item in enumerate(data["slides"][:10], start=2):
        img = Image.new("RGB", (W, H), BG_LIGHT)
        d = ImageDraw.Draw(img)

        # 상단 네이비 헤더 바
        d.rectangle([0, 0, W, 110], fill=NAVY)
        d.text((80, 35), f"해든 주간 부동산 브리핑  |  {data['period']}", font=load_font(28, bold=True), fill=WHITE)
        d.text((1680, 35), f"ISSUE {item['no']} / 10", font=load_font(28, bold=True), fill=GOLD)

        # 메인 화이트 카드
        d.rounded_rectangle([80, 145, 1840, 965], radius=28, fill=WHITE, outline=(220, 228, 240), width=2)

        # 카테고리 뱃지
        d.rounded_rectangle([140, 190, 410, 248], radius=24, fill=BLUE)
        d.text((170, 203), item["category"], font=load_font(26, bold=True), fill=WHITE)

        # 헤드라인
        d.text((140, 280), f"{item['no']}. {item['headline']}", font=f_title, fill=TEXT_DARK)
        d.line([(140, 365), (1780, 365)], fill=(225, 232, 242), width=3)

        # 본문 불릿 3개
        curr_y = 405
        for bullet in item["bullets"]:
            d.ellipse([148, curr_y + 12, 166, curr_y + 30], fill=BLUE)
            curr_y = draw_wrapped_text(d, bullet, 195, curr_y, f_bullet, TEXT_DARK, max_chars=44, line_spacing=12)
            curr_y += 18

        # 노란 전구 체크포인트 박스
        d.rounded_rectangle([140, 765, 1780, 885], radius=18, fill=TIP_BG, outline=GOLD, width=2)
        d.text((175, 790), "💡 해든 부동산 체크포인트", font=load_font(26, bold=True), fill=(180, 115, 0))
        d.text((175, 832), item["checkpoint"], font=f_tip, fill=TEXT_DARK)

        # 출처 표기
        d.text((140, 912), f"출처: {item['source']}", font=f_footer, fill=TEXT_MUTED)

        # 하단 푸터
        d.text((80, 1005), "해든 공인중개사사무소 (https://haedeun114.co.kr)  |  대표 박문성 010-2062-4600", font=f_footer, fill=TEXT_MUTED)
        d.text((1490, 1005), f"슬라이드 {idx} / 11", font=f_footer, fill=TEXT_MUTED)

        fname = f"slide_{idx:02d}.png"
        img.save(os.path.join(OUTPUT_DIR, fname), "PNG")
        saved_files.append(fname)

    # 홈페이지 연동용 메타데이터 JSON 저장
    meta = {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M KST"),
        "issue_title": data["issue_title"],
        "period": data["period"],
        "files": saved_files,
        "slides": data["slides"],
    }
    with open(os.path.join(OUTPUT_DIR, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    start_dt, end_dt = get_weekly_range()
    print(f"수집 기간: {start_dt} ~ {end_dt}")
    articles = fetch_weekly_articles(start_dt, end_dt)
    print(f"수집된 기사 수: {len(articles)}건")
    slide_data = generate_slide_content(articles, start_dt, end_dt)
    render_slides(slide_data)
    print("주간 브리핑 슬라이드 이미지 11장 생성 완료!")
