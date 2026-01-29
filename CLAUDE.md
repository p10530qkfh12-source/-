# CLAUDE.md - AI Assistant Guidelines

## Project Overview

에디터용 상품 데이터 분석 대시보드 - 쿠팡 파트너스 API를 활용하여 리뷰 에디터들이 데이터 기반의 상품 분석을 수행할 수 있도록 지원하는 Python CLI 도구입니다.

## Repository Structure

```
/
├── editor_dashboard.py    # 메인 애플리케이션 (분석 엔진, 스케줄러, CLI)
├── requirements.txt       # Python 의존성
├── .env.example          # 환경변수 템플릿
├── .gitignore            # Git 제외 파일
├── reports/              # 생성된 리포트 저장 디렉토리 (자동 생성)
└── CLAUDE.md             # AI 어시스턴트 가이드 (이 파일)
```

## Tech Stack

- **Language**: Python 3.10+
- **HTTP Client**: requests
- **Scheduling**: APScheduler
- **Config**: python-dotenv

## Key Components

### 1. CoupangPartnersAPI
쿠팡 파트너스 Open API 클라이언트. HMAC-SHA256 인증 처리.

```python
api = CoupangPartnersAPI()
products = api.search_products("키워드", limit=50)
```

### 2. ProductAnalyzer
상품 필터링 및 분석 엔진.

- `filter_products()`: 평점, 리뷰 수, 가격 등 조건 필터링
- `calculate_statistics()`: 통계 계산
- `get_price_distribution()`: 가격대별 분포
- `get_category_distribution()`: 카테고리별 분포
- `find_best_deals()`: 최고 할인 상품
- `find_best_value()`: 최고 가성비 상품

### 3. DashboardScheduler
APScheduler 기반 정기 분석 스케줄러.

- `schedule_daily()`: 매일 특정 시간
- `schedule_interval()`: N시간 간격
- `schedule_weekday()`: 평일만

### 4. ReportGenerator
분석 결과 리포트 생성.

- Console text output
- JSON export
- CSV export

## Development Commands

```bash
# 의존성 설치
pip install -r requirements.txt

# 환경변수 설정
cp .env.example .env
# .env 파일 편집하여 API 키 입력

# 실행 방법
python editor_dashboard.py -i                    # 인터랙티브 모드
python editor_dashboard.py -k "무선이어폰"        # 단일 키워드 검색
python editor_dashboard.py -k "키워드" -o out.json  # JSON 출력
```

## CLI Arguments

| Argument | Short | Description |
|----------|-------|-------------|
| `--keyword` | `-k` | 검색 키워드 |
| `--min-rating` | | 최소 평점 (default: 4.0) |
| `--min-reviews` | | 최소 리뷰 수 (default: 50) |
| `--max-price` | | 최대 가격 |
| `--output` | `-o` | 출력 파일 경로 (.json, .csv) |
| `--interactive` | `-i` | 인터랙티브 모드 |

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `COUPANG_ACCESS_KEY` | Yes | 쿠팡 파트너스 Access Key |
| `COUPANG_SECRET_KEY` | Yes | 쿠팡 파트너스 Secret Key |
| `MIN_RATING` | No | 기본 최소 평점 (default: 4.0) |
| `MIN_REVIEWS` | No | 기본 최소 리뷰 수 (default: 50) |

## Code Conventions

### Style
- Python PEP 8 준수
- Type hints 사용
- Docstrings for public methods
- Dataclasses for data models

### Logging
- `logging` 모듈 사용
- INFO 레벨 기본
- 파일 + 콘솔 동시 출력

### Error Handling
- API 오류는 예외로 전파
- 개별 상품 파싱 오류는 경고 로그 후 스킵
- 사용자 입력 오류는 친절한 메시지 출력

## Important Guidelines for AI

### DO
- 공식 API만 사용 (쿠팡 파트너스 Open API)
- 쿠팡이 제공하는 product_url 직접 사용 (이미 트래킹 포함)
- 광고 고지 문구 항상 포함
- 에디터 참고용 데이터 분석 도구 유지
- API 레이트 리밋 준수 (요청 간 1초 대기)

### DO NOT
- go.php 등 리다이렉트 기반 링크 클로킹 구현 금지
- 자동 게시용 콘텐츠 생성 금지
- 다중 사이트 자동 배포 기능 금지
- 브라우저 자동화를 통한 클릭 시뮬레이션 금지

### Adding Features
새 기능 추가 시 고려사항:
1. 단일 책임 원칙 준수
2. 기존 클래스 구조 활용
3. 환경변수로 설정 가능하게
4. 적절한 로깅 추가

## Data Flow

```
1. CoupangPartnersAPI.search_products(keyword)
   └─→ Raw API Response (list[dict])

2. ProductAnalyzer.parse_products(raw)
   └─→ list[Product]

3. ProductAnalyzer.filter_products(products)
   └─→ Filtered list[Product]

4. ProductAnalyzer.analyze(keyword, raw)
   └─→ AnalysisResult (통계, 분포 포함)

5. ReportGenerator.generate_*_report(result)
   └─→ Console output / JSON file / CSV file
```

## Testing

현재 테스트 프레임워크 미설정. 추가 시:

```bash
# pytest 사용 권장
pip install pytest pytest-asyncio
pytest tests/
```

## Deployment

이 도구는 로컬 CLI 도구로 설계됨. 서버 배포 시:
- 환경변수를 통한 설정 관리
- 로그 파일 로테이션 설정
- 스케줄러를 시스템 서비스로 등록 고려

## License

Private/Internal Use
