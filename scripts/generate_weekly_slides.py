import os
import json
import urllib.parse
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import feedparser
from google import genai
from playwright.sync_api import sync_playwright

KST = timezone(timedelta(hours=9))
WEEKLY_ROOT = "weekly"
os.makedirs(WEEKLY_ROOT, exist_ok=True)

RSS_FEEDS = [
    (
        "대구·경북 시황",
        "https://news.google.com/rss/search?q=대구+부동산+OR+대구+아파트+OR+대구+재개발&hl=ko&gl=KR&ceid=KR:ko",
    ),
    (
        "상가·공장·경공매",
        "https://news.google.com/rss/search?q=부동산+경매+OR+공매+낙찰률+OR+상가+공장+매매&hl=ko&gl=KR&ceid=KR:ko",
    ),
    (
        "정책·세제",
        "https://news.google.com/rss/search?q=국토부+부동산+OR+청약+OR+전월세+OR+취득세&hl=ko&gl=KR&ceid=KR:ko",
    ),
    (
        "한국부동산원 시황",
        "https://news.google.com/rss/search?q=한국부동산원+매매+OR+전세+OR+입주전망지수&hl=ko&gl=KR&ceid=KR:ko",
    ),
]


def get_weekly_range():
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
    publish_sat = end_friday + timedelta(seconds=1)
    week_num = (publish_sat.day - 1) // 7 + 1
    folder_name = f"{publish_sat.year}-{publish_sat.month:02d}-{week_num}w"
    period_short = f"{start_saturday.strftime('%m.%d')}~{end_friday.strftime('%m.%d')}"
    issue_badge = f"{publish_sat.year}.{publish_sat.month}월 {week_num}주차"
    issue_label = f"{publish_sat.year}년 {publish_sat.month}월 {week_num}주호 ({period_short} · 11P)"
    return start_saturday, end_friday, folder_name, issue_badge, issue_label


def fetch_weekly_articles(start_dt, end_dt):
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
                src_title = entry.get("source", {}).get("title", "주요 언론")
                collected.append(
                    {
                        "category": category,
                        "date": pub_dt.strftime("%Y-%m-%d"),
                        "title": title,
                        "source": src_title,
                    }
                )

    return collected[:35]


def generate_slide_content(articles, start_dt, end_dt, issue_label):
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    s_str = start_dt.strftime("%Y.%m.%d")
    e_str = end_dt.strftime("%Y.%m.%d")
    period_str = f"{s_str}(토) ~ {e_str}(금)"

    article_lines = "\n".join(
        [
            f"- [{a['category']} | {a['date']} | {a['source']}] {a['title']}"
            for a in articles
        ]
    )

    base_title = issue_label.split(" (")[0]
    prompt = f"""
당신은 대구 동구 거점 '해든 공인중개사사무소(대표 박문성)'의 주간 부동산 브리핑 수석 에디터입니다.
아래 수집된 뉴스({period_str}) 중 대구·경북 시황, 상가·공장·재개발, 경·공매, 부동산 정책·세제에 가장 중요한 10가지 핵심 이슈를 선별해 시각적 인포그래픽 슬라이드용 JSON 원고로 작성하세요.

[수집 기사 목록]
{article_lines}

[작성 규칙]
1. 반드시 아래 JSON 스키마만 출력하세요(마크다운 코드블록 없이 순수 JSON).
2. 총 10개의 본문 슬라이드(slides 배열 길이 10)를 작성합니다.
3. 각 슬라이드 필드 규격:
   - "no": "01" ~ "10"
   - "category": "시장 동향 분석" / "대구·경북 시황" / "경·공매 분석" / "정책·세제 가이드" 중 택1
   - "status_badge": "상승" / "회복" / "주의" / "핵심" / "기회" 중 택1
   - "region_tag": "대구·경북 전역" / "대구 수성·동구" / "경산·칠곡 산단" / "전국 공통" 등 10자 이내
   - "headline": 22자 이내 강렬한 2줄 요약 헤드라인
   - "subheadline": 36자 이내 핵심 수치/배경 부제목
   - "chart_title": 좌측 하단 차트 제목 (14자 이내, 예: "주간 시장 거래량 추이")
   - "chart_badge": 차트 우측 배지 (10자 이내, 예: "최근 6개월 흐름")
   - "chart_highlight": 차트 강조 수치 (8자 이내, 예: "+15.4%" 또는 "68.2%")
   - "chart_points": 차트 꺾은선 높이 비율 6개 정수 배열 (20~95 사이 숫자, 기사 흐름에 맞게 설정, 예: [30, 42, 38, 55, 48, 82])
   - "chart_labels": 차트 X축 라벨 6개 배열 (예: ["7월", "8월", "9월", "10월", "11월", "12월"])
   - "cards": 3개의 핵심 분석 카드 배열. 각 카드는 {{"tag": "상승", "title": "8자 이내 소제목", "desc": "38자 이내 구체적 실무 설명"}} 형태
   - "checkpoint": 하단 실전 체크포인트 한 줄 (55자 이내)
   - "source": 출처 언론사 및 날짜

{{
  "issue_title": "{base_title} 해든 주간 부동산 브리핑",
  "period": "{period_str}",
  "slides": [
    {{
      "no": "01",
      "category": "시장 동향 분석",
      "status_badge": "상승",
      "region_tag": "대구·경북 전역",
      "headline": "대구·경북 상업용 부동산 및 상가·공장 시장 회복세",
      "subheadline": "금리 완화 및 투자 심리 개선으로 거래량 및 문의 15.4% 증가",
      "chart_title": "해든 부동산 시장 동향",
      "chart_badge": "월간 거래량 추이",
      "chart_highlight": "+15.4%",
      "chart_points": [28, 45, 36, 58, 49, 85],
      "chart_labels": ["7월", "8월", "9월", "10월", "11월", "12월"],
      "cards": [
        {{"tag": "상승", "title": "거래량 반등", "desc": "수성구·동구 중심 상가 임대차 및 매매 거래량 점진적 회복"}},
        {{"tag": "회복", "title": "공장·물류 시설", "desc": "대구 동구·경산·칠곡 산업단지 제조공장 및 창고 매수세 유입"}},
        {{"tag": "핵심", "title": "투자 전략 제언", "desc": "금리 인하 선반영 매물 선별 및 경공매 활용한 저점 매수 타이밍"}}
      ],
      "checkpoint": "급매물 및 경공매 유찰 물건 중심의 보수적 수익률 분석 권장",
      "source": "한국부동산원 · 주요 언론 종합"
    }}
  ]
}}
"""
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    raw = response.text.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    return json.loads(raw)


def get_slide_image_b64(slide_num):
    themes = [
        ("#1E3A8A", "#2563EB", "상업용 빌딩·상가 상권 분석", "M120 260V110l70-30v180H120zm90 0V70l90-30v220h-90zm110 0V130l70 25v105h-70z"),
        ("#064E3B", "#059669", "산업단지·제조공장·물류센터", "M80 260V150l60-35v35l60-35v35l60-35v145H80zm200 0V90h45v170h-45z"),
        ("#4C1D95", "#7C3AED", "도시정비·재개발·재건축 사업", "M140 260V95h110v165H140zm-40 0V145h30v115h-30zm160 0V125h35v135h-35zM185 50h20v45h-20z"),
        ("#7C2D12", "#EA580C", "법원 경매·공매·권리분석 전략", "M110 245h180v20H110zm30-20h120v15H140zm45-135l65 65-20 20-65-65zm-55 55l40 40-15 15-40-40z"),
        ("#0F172A", "#0284C7", "대구·경북 아파트·주거 시황", "M100 260V115h75v145H100zm95 0V80h85v180h-85zm105 0V135h65v125h-65z"),
        ("#134E4A", "#0D9488", "금리·대출·부동산 금융 동향", "M95 225l65-65 45 40 85-95 20 18-105 117-45-40-45 45zm180-130h45v45h-18V113h-27z"),
        ("#312E81", "#4F46E5", "국토부 정책·세제·청약 가이드", "M125 70h150v190H125zm30 40h90v14h-90zm0 38h90v14h-90zm0 38h60v14h-60z"),
        ("#701A75", "#C026D3", "상권 활성화·임대 수익률 분석", "M105 245V175h38v70h-38zm55 0V140h38v105h-38zm55 0V105h38v140h-38zm55 0V70h38v175h-38z"),
        ("#1E293B", "#475569", "교통망·역세권·인프라 개발", "M90 250l55-160h110l55 160h-32l-14-42H136l-14 42H90zm58-72h104l-20-60h-64l-20 60z"),
        ("#0C4A6E", "#0369A1", "해든 공인중개사 주간 핵심 제언", "M200 65l105 45v70c0 62-45 112-105 128-60-16-105-66-105-128v-70l105-45z")
    ]
    c1, c2, label, path_d = themes[(slide_num - 1) % len(themes)]
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="880" height="420" viewBox="0 0 880 420">
      <defs>
        <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stop-color="{c1}"/>
          <stop offset="100%" stop-color="{c2}"/>
        </linearGradient>
        <pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse">
          <path d="M 40 0 L 0 0 0 40" fill="none" stroke="rgba(255,255,255,0.07)" stroke-width="1"/>
        </pattern>
      </defs>
      <rect width="880" height="420" fill="url(#bg)"/>
      <rect width="880" height="420" fill="url(#grid)"/>
      <circle cx="200" cy="195" r="135" fill="rgba(255,255,255,0.08)"/>
      <g transform="translate(0, 25)">
        <path d="{path_d}" fill="#F5B82E" opacity="0.92"/>
      </g>
      <text x="410" y="185" fill="#F5B82E" font-family="sans-serif" font-size="22" font-weight="800">ISSUE {slide_num:02d} · FIELD VISUAL</text>
      <text x="410" y="232" fill="#FFFFFF" font-family="sans-serif" font-size="34" font-weight="900">{label}</text>
      <line x1="410" y1="258" x2="780" y2="258" stroke="rgba(255,255,255,0.25)" stroke-width="2"/>
      <text x="410" y="292" fill="#E2E8F0" font-family="sans-serif" font-size="20" font-weight="600">대구·경북 상가·공장·재개발·경공매 실무 브리핑</text>
    </svg>'''
    return "data:image/svg+xml;utf8," + urllib.parse.quote(svg)


def build_svg_chart(points, labels, highlight):
    if not points or len(points) < 6:
        points = [30, 45, 38, 60, 52, 85]
    if not labels or len(labels) < 6:
        labels = ["1기", "2기", "3기", "4기", "5기", "현재"]

    xs = [65, 165, 265, 365, 465, 565]
    ys = [int(210 - (max(15, min(95, p)) * 1.6)) for p in points[:6]]

    poly_pts = " ".join([f"{x},{y}" for x, y in zip(xs, ys)])
    area_pts = f"{xs[0]},215 {poly_pts} {xs[-1]},215"

    circles = ""
    texts = ""
    for i, (x, y, lbl) in enumerate(zip(xs, ys, labels[:6])):
        r = 8 if i == 5 else 6
        fill = "#F5B82E" if i == 5 else "#FFFFFF"
        circles += f'<circle cx="{x}" cy="{y}" r="{r}" fill="{fill}" stroke="#F5B82E" stroke-width="3"/>'
        texts += f'<text x="{x}" y="242" fill="#94A3B8" font-size="16" font-weight="600" text-anchor="middle">{lbl}</text>'

    b_vals = [max(30, int(p * 1.1)) for p in points[-3:]]
    bars_svg = ""
    bar_xs = [650, 705, 760]
    for idx, (bx, bh, blbl) in enumerate(zip(bar_xs, b_vals, labels[-3:])):
        by = 215 - bh
        bcolor = "#F5B82E" if idx == 2 else "#64748B"
        bars_svg += f'<rect x="{bx}" y="{by}" width="36" height="{bh}" rx="6" fill="{bcolor}"/>'
        bars_svg += f'<text x="{bx+18}" y="242" fill="#94A3B8" font-size="15" font-weight="600" text-anchor="middle">{blbl}</text>'

    return f"""
    <svg width="820" height="255" viewBox="0 0 820 255" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <linearGradient id="lineGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#F5B82E" stop-opacity="0.35"/>
          <stop offset="100%" stop-color="#F5B82E" stop-opacity="0.0"/>
        </linearGradient>
      </defs>
      <line x1="40" y1="65" x2="595" y2="65" stroke="#1E3A5F" stroke-dasharray="4 4"/>
      <line x1="40" y1="115" x2="595" y2="115" stroke="#1E3A5F" stroke-dasharray="4 4"/>
      <line x1="40" y1="165" x2="595" y2="165" stroke="#1E3A5F" stroke-dasharray="4 4"/>
      <line x1="40" y1="215" x2="805" y2="215" stroke="#334155" stroke-width="2"/>
      <polygon points="{area_pts}" fill="url(#lineGrad)"/>
      <polyline fill="none" stroke="#F5B82E" stroke-width="5" stroke-linecap="round" stroke-linejoin="round" points="{poly_pts}"/>
      {circles}
      {texts}
      <text x="{xs[-1]}" y="{ys[-1] - 18}" fill="#F5B82E" font-size="24" font-weight="800" text-anchor="middle">{highlight}</text>
      <line x1="620" y1="45" x2="620" y2="225" stroke="#1E3A5F" stroke-width="2"/>
      {bars_svg}
      <text x="778" y="{215 - b_vals[-1] - 12}" fill="#F5B82E" font-size="20" font-weight="800" text-anchor="middle">핵심</text>
    </svg>
    """


def render_cover_html(data, issue_badge):
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css" rel="stylesheet">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: 'Pretendard', sans-serif; }}
  body {{
    width: 1920px; height: 1080px;
    background: radial-gradient(circle at 82% 25%, #1E3A5F 0%, #0D1B30 60%, #081120 100%);
    color: #FFFFFF; display: flex; flex-direction: column; justify-content: space-between;
    padding: 85px 110px; position: relative; overflow: hidden;
  }}
  .grid-bg {{
    position: absolute; inset: 0;
    background-image: linear-gradient(rgba(255,255,255,0.03) 1px, transparent 1px),
                      linear-gradient(90deg, rgba(255,255,255,0.03) 1px, transparent 1px);
    background-size: 60px 60px; pointer-events: none;
  }}
  .top-bar {{ display: flex; justify-content: space-between; align-items: center; z-index: 2; }}
  .brand-pill {{
    display: inline-flex; align-items: center; gap: 14px;
    background: rgba(245, 184, 46, 0.14); border: 2px solid #F5B82E;
    padding: 14px 30px; border-radius: 50px; color: #F5B82E; font-size: 26px; font-weight: 800;
  }}
  .issue-tag {{
    background: #2563EB; padding: 14px 32px; border-radius: 14px; font-size: 26px; font-weight: 800;
  }}
  .hero {{ z-index: 2; margin-top: -20px; }}
  .hero-sub {{ color: #93C5FD; font-size: 34px; font-weight: 700; letter-spacing: 2px; margin-bottom: 22px; }}
  .hero-title {{ font-size: 86px; font-weight: 900; line-height: 1.18; letter-spacing: -1.5px; margin-bottom: 28px; }}
  .hero-title span {{ color: #F5B82E; }}
  .hero-period {{
    display: inline-block; background: rgba(255,255,255,0.08); border-left: 6px solid #F5B82E;
    padding: 18px 34px; font-size: 32px; color: #E2E8F0; border-radius: 0 14px 14px 0;
  }}
  .bottom-card {{
    z-index: 2; background: rgba(15, 29, 52, 0.9); border: 1.5px solid rgba(245, 184, 46, 0.4);
    border-radius: 26px; padding: 42px 55px; display: flex; justify-content: space-between; align-items: center;
    box-shadow: 0 25px 50px rgba(0,0,0,0.4);
  }}
  .office-name {{ font-size: 38px; font-weight: 800; margin-bottom: 12px; }}
  .office-desc {{ font-size: 26px; color: #CBD5E1; }}
  .contact-box {{ text-align: right; }}
  .domain {{ font-size: 34px; font-weight: 800; color: #F5B82E; margin-bottom: 10px; }}
  .tel {{ font-size: 26px; color: #E2E8F0; font-weight: 600; }}
</style>
</head>
<body>
  <div class="grid-bg"></div>
  <div class="top-bar">
    <div class="brand-pill">🏢 해든 공인중개사사무소 | WEEKLY REAL ESTATE BRIEFING</div>
    <div class="issue-tag">{issue_badge} · 핵심 10선</div>
  </div>
  <div class="hero">
    <div class="hero-sub">DAEGU & GYEONGBUK COMMERCIAL · INDUSTRIAL · AUCTION</div>
    <div class="hero-title">해든 <span>주간 부동산</span> 브리핑</div>
    <div class="hero-period">집계 기간: {data['period']} &nbsp;|&nbsp; 실무자 관점 10대 핵심 이슈 요약</div>
  </div>
  <div class="bottom-card">
    <div>
      <div class="office-name">해든 공인중개사사무소 (대표 박문성)</div>
      <div class="office-desc">대구 동구 거점 · 대구·경북 상가 · 공장 · 재개발 · 경·공매 권리분석 총괄</div>
    </div>
    <div class="contact-box">
      <div class="domain">🌐 https://haedeun114.co.kr</div>
      <div class="tel">📞 직통 상담: 010-2062-4600 &nbsp;|&nbsp; 유튜브: 박씨네 보험톡</div>
    </div>
  </div>
</body>
</html>"""


def render_slide_html(item, idx, data, issue_badge, photo_url):
    svg_chart = build_svg_chart(
        item.get("chart_points", []),
        item.get("chart_labels", []),
        item.get("chart_highlight", "+12.5%"),
    )

    cards = item.get("cards", [])[:3]
    while len(cards) < 3:
        cards.append({"tag": "핵심", "title": "실무 점검", "desc": "현장 권리분석 및 수익률 검토 필수"})

    icons = ["📈", "🏭", "📋"]
    cards_html = ""
    for c_idx, card in enumerate(cards):
        badge_cls = "badge-gold" if c_idx == 0 else ("badge-blue" if c_idx == 1 else "badge-navy")
        cards_html += f"""
        <div class="mini-card">
          <div class="mini-card-top">
            <span class="mini-icon">{icons[c_idx]}</span>
            <span class="mini-badge {badge_cls}">{card.get('tag', '핵심')}</span>
          </div>
          <div class="mini-title">0{c_idx+1} {card.get('title', '')}</div>
          <div class="mini-desc">{card.get('desc', '')}</div>
        </div>
        """

    img_tag = f'<img src="{photo_url}" alt="news visual"/>' if photo_url else ""

    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<link href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard/dist/web/static/pretendard.css" rel="stylesheet">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; font-family: 'Pretendard', sans-serif; }}
  body {{
    width: 1920px; height: 1080px; background: #F1F5F9;
    display: flex; flex-direction: column; justify-content: space-between; overflow: hidden;
  }}
  .header {{
    height: 112px; background: linear-gradient(90deg, #0D1B30 0%, #162B4D 100%);
    border-bottom: 5px solid #F5B82E; padding: 0 65px;
    display: flex; justify-content: space-between; align-items: center; color: #FFFFFF;
  }}
  .h-left {{ display: flex; align-items: center; gap: 20px; }}
  .h-logo {{ font-size: 34px; font-weight: 900; letter-spacing: -0.5px; }}
  .h-logo span {{ color: #F5B82E; }}
  .h-sub-pill {{
    background: rgba(245, 184, 46, 0.18); border: 1.5px solid #F5B82E;
    color: #F5B82E; padding: 6px 18px; border-radius: 8px; font-size: 20px; font-weight: 800;
  }}
  .h-issue {{
    background: #2563EB; color: #FFFFFF; padding: 7px 20px; border-radius: 8px;
    font-size: 20px; font-weight: 700;
  }}
  .h-right {{ text-align: right; font-size: 22px; color: #E2E8F0; font-weight: 600; }}
  .h-right strong {{ color: #F5B82E; }}

  .main {{
    flex: 1; padding: 38px 65px 26px 65px;
    display: grid; grid-template-columns: 860px 1fr; gap: 42px;
  }}
  .left-col {{ display: flex; flex-direction: column; justify-content: space-between; }}
  .issue-meta {{ display: flex; align-items: center; gap: 14px; margin-bottom: 16px; }}
  .issue-num {{ font-size: 30px; font-weight: 900; color: #0D1B30; }}
  .cat-badge {{
    background: #F5B82E; color: #0D1B30; padding: 6px 18px; border-radius: 8px;
    font-size: 21px; font-weight: 800;
  }}
  .headline {{
    font-size: 52px; font-weight: 900; color: #0F172A; line-height: 1.24;
    letter-spacing: -1.2px; margin-bottom: 16px; word-break: keep-all;
  }}
  .subheadline {{
    font-size: 26px; font-weight: 600; color: #334155; line-height: 1.4;
    margin-bottom: 24px; word-break: keep-all;
  }}
  .chart-box {{
    background: linear-gradient(145deg, #0F203C 0%, #183158 100%);
    border-radius: 24px; padding: 26px 30px 18px 30px;
    box-shadow: 0 16px 32px rgba(13, 27, 48, 0.16);
  }}
  .chart-header {{
    display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;
  }}
  .chart-title {{ color: #FFFFFF; font-size: 25px; font-weight: 800; }}
  .chart-badge {{
    background: rgba(255,255,255,0.12); color: #CBD5E1;
    padding: 6px 16px; border-radius: 8px; font-size: 18px; font-weight: 700;
  }}

  .right-col {{ display: flex; flex-direction: column; justify-content: space-between; }}
  .photo-card {{
    position: relative; width: 100%; height: 420px; border-radius: 24px; overflow: hidden;
    background: linear-gradient(135deg, #1E3A5F, #2563EB);
    box-shadow: 0 14px 28px rgba(15, 23, 42, 0.12);
    border: 3px solid #FFFFFF;
  }}
  .photo-card img {{
    width: 100%; height: 100%; object-fit: cover; display: block;
  }}
  .status-pill {{
    position: absolute; top: 20px; right: 20px;
    background: #DC2626; color: #FFFFFF; padding: 8px 22px; border-radius: 10px;
    font-size: 21px; font-weight: 800; box-shadow: 0 4px 12px rgba(0,0,0,0.25);
  }}
  .region-pill {{
    position: absolute; bottom: 20px; right: 20px;
    background: rgba(13, 27, 48, 0.88); color: #F5B82E;
    border: 1.5px solid #F5B82E; padding: 9px 22px; border-radius: 10px;
    font-size: 21px; font-weight: 800;
  }}
  .cards-row {{
    display: grid; grid-template-columns: repeat(3, 1fr); gap: 18px;
  }}
  .mini-card {{
    background: #FFFFFF; border-radius: 20px; padding: 22px 20px;
    border: 1.5px solid #E2E8F0; box-shadow: 0 8px 20px rgba(15, 23, 42, 0.05);
    display: flex; flex-direction: column; justify-content: space-between; height: 270px;
  }}
  .mini-card-top {{ display: flex; justify-content: space-between; align-items: center; }}
  .mini-icon {{ font-size: 34px; }}
  .mini-badge {{
    padding: 4px 12px; border-radius: 6px; font-size: 16px; font-weight: 800; color: #FFFFFF;
  }}
  .badge-gold {{ background: #D97706; }}
  .badge-blue {{ background: #2563EB; }}
  .badge-navy {{ background: #0D1B30; }}
  .mini-title {{ font-size: 24px; font-weight: 900; color: #0F172A; margin: 10px 0 8px 0; }}
  .mini-desc {{ font-size: 19px; font-weight: 500; color: #475569; line-height: 1.42; word-break: keep-all; }}

  .tip-bar {{
    background: #FFFBEB; border: 2px solid #F5B82E; border-radius: 14px;
    padding: 14px 24px; display: flex; justify-content: space-between; align-items: center;
  }}
  .tip-text {{ font-size: 21px; font-weight: 800; color: #78350F; }}
  .tip-src {{ font-size: 17px; font-weight: 600; color: #64748B; }}

  .footer {{
    height: 62px; background: #0D1B30; color: #E2E8F0; padding: 0 65px;
    display: flex; justify-content: space-between; align-items: center; font-size: 21px; font-weight: 600;
  }}
  .footer span {{ color: #F5B82E; font-weight: 800; }}
</style>
</head>
<body>
  <div class="header">
    <div class="h-left">
      <div class="h-logo">🏢 <span>해든</span> 공인중개사사무소</div>
      <div class="h-sub-pill">WEEKLY REAL ESTATE BRIEFING</div>
      <div class="h-issue">{issue_badge}</div>
    </div>
    <div class="h-right">
      대표 박문성 &nbsp;|&nbsp; 대구·경북 상가·공장·재개발·경공매 전문 &nbsp;|&nbsp; <strong>haedeun114.co.kr</strong>
    </div>
  </div>

  <div class="main">
    <div class="left-col">
      <div>
        <div class="issue-meta">
          <span class="issue-num">[핵심 이슈 {item['no']}]</span>
          <span class="cat-badge">{item['category']}</span>
        </div>
        <div class="headline">{item['headline']}</div>
        <div class="subheadline">{item['subheadline']}</div>
      </div>
      <div class="chart-box">
        <div class="chart-header">
          <div class="chart-title">{item.get('chart_title', '주간 핵심 지표 동향')}</div>
          <div class="chart-badge">{item.get('chart_badge', '시장 흐름 요약')}</div>
        </div>
        {svg_chart}
      </div>
    </div>

    <div class="right-col">
      <div class="photo-card">
        {img_tag}
        <div class="status-pill">{item.get('status_badge', '핵심')}</div>
        <div class="region-pill">📍 {item.get('region_tag', '대구·경북 전역')}</div>
      </div>

      <div class="cards-row">
        {cards_html}
      </div>

      <div class="tip-bar">
        <div class="tip-text">💡 실전 체크포인트: {item['checkpoint']}</div>
        <div class="tip-src">출처: {item['source']}</div>
      </div>
    </div>
  </div>

  <div class="footer">
    <div><span>해든 공인중개사사무소</span> &nbsp;|&nbsp; 대구 동구 거점·상가·공장·재개발·경공매·화재보험 &nbsp;|&nbsp; 직통: 010-2062-4600</div>
    <div><span>haedeun114.co.kr</span> &nbsp;|&nbsp; 슬라이드 {idx} / 11</div>
  </div>
</body>
</html>"""


def render_slides(data, folder_name, issue_badge, issue_label):
    out_dir = os.path.join(WEEKLY_ROOT, folder_name)
    os.makedirs(out_dir, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})

        # 1. 표지 슬라이드 (1.png)
        page.set_content(render_cover_html(data, issue_badge), wait_until="networkidle")
        page.screenshot(path=os.path.join(out_dir, "1.png"))

        # 2. 본문 슬라이드 10장 (2.png ~ 11.png)
        for idx, item in enumerate(data["slides"][:10], start=2):
            photo_url = get_slide_image_b64(idx - 1)
            html_str = render_slide_html(item, idx, data, issue_badge, photo_url)
            page.set_content(html_str, wait_until="networkidle")
            page.screenshot(path=os.path.join(out_dir, f"{idx}.png"))

        browser.close()

    # weekly/issues.json 아카이브 목록 자동 갱신
    issues_path = os.path.join(WEEKLY_ROOT, "issues.json")
    issues = []
    if os.path.exists(issues_path):
        try:
            with open(issues_path, "r", encoding="utf-8") as f:
                issues = json.load(f)
        except Exception:
            issues = []

    issues = [x for x in issues if x.get("folder") != folder_name]
    issues.insert(0, {"folder": folder_name, "label": issue_label, "pages": 11})

    with open(issues_path, "w", encoding="utf-8") as f:
        json.dump(issues, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    start_dt, end_dt, folder_name, issue_badge, issue_label = get_weekly_range()
    print(f"수집 기간: {start_dt} ~ {end_dt} -> 폴더: {folder_name}")
    articles = fetch_weekly_articles(start_dt, end_dt)
    print(f"수집된 기사 수: {len(articles)}건")
    slide_data = generate_slide_content(articles, start_dt, end_dt, issue_label)
    render_slides(slide_data, folder_name, issue_badge, issue_label)
    print("인포그래픽 주간 브리핑 슬라이드 11장(1.png ~ 11.png) 생성 완료!")
