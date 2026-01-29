# editor_dashboard.py - 에디터용 상품 데이터 분석 대시보드
# 추가 분석 기능 + 스케줄링 포함

import os
import hmac
import hashlib
import time
import json
import logging
from datetime import datetime
from dataclasses import dataclass, field, asdict
from typing import Optional
from pathlib import Path

import requests
from dotenv import load_dotenv
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.schedulers.background import BackgroundScheduler

# 환경변수 로드
load_dotenv()

# 로깅 설정
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler('dashboard.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


# =============================================================================
# 데이터 모델
# =============================================================================

@dataclass
class Product:
    """상품 정보 데이터 클래스"""
    product_id: str
    name: str
    price: int
    original_price: int
    rating: float
    review_count: int
    category: str
    product_url: str  # 쿠팡 파트너스 공식 트래킹 URL
    image_url: str
    is_rocket: bool = False
    is_free_shipping: bool = False
    discount_rate: float = 0.0

    def __post_init__(self):
        """할인율 자동 계산"""
        if self.original_price > 0 and self.original_price > self.price:
            self.discount_rate = round((1 - self.price / self.original_price) * 100, 1)

    @property
    def value_score(self) -> float:
        """가성비 점수 (평점 * log(리뷰수) / 정규화된 가격)"""
        import math
        if self.price == 0:
            return 0
        review_factor = math.log10(self.review_count + 1) + 1
        return round((self.rating * review_factor) / (self.price / 100000), 2)

    @property
    def price_tier(self) -> str:
        """가격대 분류"""
        if self.price < 10000:
            return "1만원 미만"
        elif self.price < 30000:
            return "1-3만원"
        elif self.price < 50000:
            return "3-5만원"
        elif self.price < 100000:
            return "5-10만원"
        else:
            return "10만원 이상"


@dataclass
class AnalysisResult:
    """분석 결과 데이터"""
    keyword: str
    timestamp: str
    total_count: int
    filtered_count: int
    products: list[Product]
    statistics: dict = field(default_factory=dict)
    price_distribution: dict = field(default_factory=dict)
    category_distribution: dict = field(default_factory=dict)


# =============================================================================
# API 클라이언트
# =============================================================================

class CoupangPartnersAPI:
    """쿠팡 파트너스 공식 API 클라이언트"""

    def __init__(self):
        self.access_key = os.getenv("COUPANG_ACCESS_KEY")
        self.secret_key = os.getenv("COUPANG_SECRET_KEY")
        self.base_url = "https://api-gateway.coupang.com"

        if not self.access_key or not self.secret_key:
            raise ValueError("COUPANG_ACCESS_KEY, COUPANG_SECRET_KEY 환경변수를 설정하세요.")

    def _generate_signature(self, method: str, path: str, timestamp: str) -> str:
        """HMAC-SHA256 서명 생성"""
        message = f"{timestamp}{method}{path}"
        signature = hmac.new(
            self.secret_key.encode('utf-8'),
            message.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        return signature

    def _make_request(self, method: str, path: str, params: dict = None) -> dict:
        """API 요청 실행"""
        timestamp = str(int(time.time() * 1000))
        signature = self._generate_signature(method, path, timestamp)

        headers = {
            "Authorization": (
                f"CEA algorithm=HmacSHA256, access-key={self.access_key}, "
                f"signed-date={timestamp}, signature={signature}"
            ),
            "Content-Type": "application/json"
        }

        url = f"{self.base_url}{path}"

        try:
            if method == "GET":
                response = requests.get(url, headers=headers, params=params, timeout=30)
            else:
                response = requests.post(url, headers=headers, json=params, timeout=30)

            response.raise_for_status()
            return response.json()

        except requests.exceptions.RequestException as e:
            logger.error(f"API 요청 실패: {e}")
            raise

    def search_products(self, keyword: str, limit: int = 50) -> list[dict]:
        """키워드로 상품 검색"""
        path = "/v2/providers/affiliate_open_api/apis/openapi/products/search"
        params = {"keyword": keyword, "limit": limit}

        logger.info(f"'{keyword}' 키워드 검색 중... (limit: {limit})")

        result = self._make_request("GET", path, params)
        products = result.get("data", {}).get("productData", [])

        logger.info(f"검색 완료: {len(products)}개 상품 발견")
        return products

    def get_product_details(self, product_id: str) -> dict:
        """상품 상세 정보 조회"""
        path = f"/v2/providers/affiliate_open_api/apis/openapi/products/{product_id}"
        return self._make_request("GET", path)


# =============================================================================
# 분석 엔진
# =============================================================================

class ProductAnalyzer:
    """상품 분석 및 필터링 엔진"""

    def __init__(
        self,
        min_rating: float = 4.0,
        min_reviews: int = 50,
        max_price: Optional[int] = None,
        min_price: Optional[int] = None,
        categories: Optional[list[str]] = None,
        rocket_only: bool = False
    ):
        self.min_rating = min_rating
        self.min_reviews = min_reviews
        self.max_price = max_price
        self.min_price = min_price
        self.categories = categories
        self.rocket_only = rocket_only

    def parse_products(self, raw_products: list[dict]) -> list[Product]:
        """API 응답을 Product 객체로 변환"""
        products = []

        for p in raw_products:
            try:
                product = Product(
                    product_id=str(p.get("productId", "")),
                    name=p.get("productName", ""),
                    price=int(p.get("productPrice", 0)),
                    original_price=int(p.get("originalPrice", p.get("productPrice", 0))),
                    rating=float(p.get("rating", 0)),
                    review_count=int(p.get("reviewCount", 0)),
                    category=p.get("categoryName", "기타"),
                    product_url=p.get("productUrl", ""),
                    image_url=p.get("productImage", ""),
                    is_rocket=p.get("isRocket", False),
                    is_free_shipping=p.get("isFreeShipping", False)
                )
                products.append(product)
            except (ValueError, TypeError) as e:
                logger.warning(f"상품 파싱 오류: {e}")
                continue

        return products

    def filter_products(self, products: list[Product]) -> list[Product]:
        """조건에 맞는 상품 필터링"""
        filtered = []

        for p in products:
            # 평점 필터
            if p.rating < self.min_rating:
                continue

            # 리뷰 수 필터
            if p.review_count < self.min_reviews:
                continue

            # 가격 범위 필터
            if self.min_price and p.price < self.min_price:
                continue
            if self.max_price and p.price > self.max_price:
                continue

            # 카테고리 필터
            if self.categories and p.category not in self.categories:
                continue

            # 로켓배송 필터
            if self.rocket_only and not p.is_rocket:
                continue

            filtered.append(p)

        return filtered

    def sort_products(
        self,
        products: list[Product],
        sort_by: str = "value_score",
        descending: bool = True
    ) -> list[Product]:
        """상품 정렬"""
        sort_keys = {
            "value_score": lambda x: x.value_score,
            "price": lambda x: x.price,
            "rating": lambda x: x.rating,
            "review_count": lambda x: x.review_count,
            "discount_rate": lambda x: x.discount_rate
        }

        key_func = sort_keys.get(sort_by, sort_keys["value_score"])
        return sorted(products, key=key_func, reverse=descending)

    def calculate_statistics(self, products: list[Product]) -> dict:
        """통계 계산"""
        if not products:
            return {}

        prices = [p.price for p in products]
        ratings = [p.rating for p in products]
        reviews = [p.review_count for p in products]

        return {
            "price": {
                "min": min(prices),
                "max": max(prices),
                "avg": round(sum(prices) / len(prices)),
                "median": sorted(prices)[len(prices) // 2]
            },
            "rating": {
                "min": min(ratings),
                "max": max(ratings),
                "avg": round(sum(ratings) / len(ratings), 2)
            },
            "review_count": {
                "min": min(reviews),
                "max": max(reviews),
                "avg": round(sum(reviews) / len(reviews)),
                "total": sum(reviews)
            },
            "rocket_delivery_ratio": round(
                sum(1 for p in products if p.is_rocket) / len(products) * 100, 1
            )
        }

    def get_price_distribution(self, products: list[Product]) -> dict:
        """가격대별 분포 분석"""
        distribution = {}

        for p in products:
            tier = p.price_tier
            if tier not in distribution:
                distribution[tier] = {"count": 0, "products": []}
            distribution[tier]["count"] += 1
            distribution[tier]["products"].append(p.name[:30])

        return distribution

    def get_category_distribution(self, products: list[Product]) -> dict:
        """카테고리별 분포 분석"""
        distribution = {}

        for p in products:
            cat = p.category
            if cat not in distribution:
                distribution[cat] = {"count": 0, "avg_price": 0, "avg_rating": 0}
            distribution[cat]["count"] += 1

        # 평균 계산
        for cat in distribution:
            cat_products = [p for p in products if p.category == cat]
            distribution[cat]["avg_price"] = round(
                sum(p.price for p in cat_products) / len(cat_products)
            )
            distribution[cat]["avg_rating"] = round(
                sum(p.rating for p in cat_products) / len(cat_products), 2
            )

        return distribution

    def find_best_deals(self, products: list[Product], top_n: int = 5) -> list[Product]:
        """최고 할인 상품 찾기"""
        discounted = [p for p in products if p.discount_rate > 0]
        return sorted(discounted, key=lambda x: x.discount_rate, reverse=True)[:top_n]

    def find_best_value(self, products: list[Product], top_n: int = 5) -> list[Product]:
        """최고 가성비 상품 찾기"""
        return sorted(products, key=lambda x: x.value_score, reverse=True)[:top_n]

    def find_most_reviewed(self, products: list[Product], top_n: int = 5) -> list[Product]:
        """리뷰 최다 상품 찾기"""
        return sorted(products, key=lambda x: x.review_count, reverse=True)[:top_n]

    def compare_products(self, products: list[Product]) -> list[dict]:
        """상품 비교 테이블 생성"""
        return [
            {
                "이름": p.name[:40],
                "가격": f"{p.price:,}원",
                "평점": f"{p.rating}⭐",
                "리뷰": f"{p.review_count:,}개",
                "가성비": p.value_score,
                "할인율": f"{p.discount_rate}%" if p.discount_rate > 0 else "-",
                "로켓": "✓" if p.is_rocket else "-"
            }
            for p in products
        ]

    def analyze(self, keyword: str, raw_products: list[dict]) -> AnalysisResult:
        """전체 분석 실행"""
        products = self.parse_products(raw_products)
        filtered = self.filter_products(products)
        sorted_products = self.sort_products(filtered)

        return AnalysisResult(
            keyword=keyword,
            timestamp=datetime.now().isoformat(),
            total_count=len(products),
            filtered_count=len(filtered),
            products=sorted_products,
            statistics=self.calculate_statistics(filtered),
            price_distribution=self.get_price_distribution(filtered),
            category_distribution=self.get_category_distribution(filtered)
        )


# =============================================================================
# 리포트 생성기
# =============================================================================

class ReportGenerator:
    """분석 리포트 생성"""

    DISCLOSURE = """
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📢 광고 고지 (Advertising Disclosure)
이 콘텐츠에는 제휴 링크가 포함되어 있습니다. 링크를 통해 구매 시
당사는 일정 수수료를 받을 수 있으며, 이는 구매자에게 추가 비용을
발생시키지 않습니다.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
"""

    def generate_console_report(self, result: AnalysisResult) -> str:
        """콘솔용 텍스트 리포트"""
        lines = [
            "",
            "═" * 70,
            f"📊 '{result.keyword}' 분석 리포트",
            f"   생성 시간: {result.timestamp}",
            "═" * 70,
            "",
            f"📌 요약: 총 {result.total_count}개 중 {result.filtered_count}개 고객검증 상품",
            ""
        ]

        # 통계 정보
        if result.statistics:
            stats = result.statistics
            lines.extend([
                "📈 통계",
                "─" * 40,
                f"  가격 범위: {stats['price']['min']:,}원 ~ {stats['price']['max']:,}원",
                f"  평균 가격: {stats['price']['avg']:,}원",
                f"  평균 평점: {stats['rating']['avg']}⭐",
                f"  총 리뷰 수: {stats['review_count']['total']:,}개",
                f"  로켓배송 비율: {stats['rocket_delivery_ratio']}%",
                ""
            ])

        # 가격대 분포
        if result.price_distribution:
            lines.extend(["💰 가격대 분포", "─" * 40])
            for tier, data in result.price_distribution.items():
                lines.append(f"  {tier}: {data['count']}개")
            lines.append("")

        # 카테고리 분포
        if result.category_distribution:
            lines.extend(["📁 카테고리 분포", "─" * 40])
            for cat, data in sorted(
                result.category_distribution.items(),
                key=lambda x: x[1]['count'],
                reverse=True
            )[:5]:
                lines.append(
                    f"  {cat}: {data['count']}개 (평균 {data['avg_price']:,}원, {data['avg_rating']}⭐)"
                )
            lines.append("")

        # 상위 상품
        lines.extend(["🏆 TOP 10 가성비 상품", "─" * 40])
        for i, p in enumerate(result.products[:10], 1):
            rocket = "🚀" if p.is_rocket else "  "
            discount = f" -{p.discount_rate}%" if p.discount_rate > 0 else ""
            lines.extend([
                f"  [{i}] {p.name[:50]}",
                f"      {rocket} {p.price:,}원{discount} | {p.rating}⭐ | 리뷰 {p.review_count:,}개 | 가성비 {p.value_score}",
                f"      🔗 {p.product_url[:70]}...",
                ""
            ])

        lines.append(self.DISCLOSURE)

        return "\n".join(lines)

    def generate_json_report(self, result: AnalysisResult, filepath: str) -> None:
        """JSON 파일로 저장"""
        data = {
            "keyword": result.keyword,
            "timestamp": result.timestamp,
            "summary": {
                "total_count": result.total_count,
                "filtered_count": result.filtered_count
            },
            "statistics": result.statistics,
            "price_distribution": result.price_distribution,
            "category_distribution": result.category_distribution,
            "products": [asdict(p) for p in result.products],
            "disclosure": "이 콘텐츠에는 제휴 링크가 포함되어 있습니다."
        }

        Path(filepath).parent.mkdir(parents=True, exist_ok=True)

        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

        logger.info(f"JSON 리포트 저장: {filepath}")

    def generate_csv_report(self, result: AnalysisResult, filepath: str) -> None:
        """CSV 파일로 저장"""
        import csv

        Path(filepath).parent.mkdir(parents=True, exist_ok=True)

        with open(filepath, 'w', encoding='utf-8-sig', newline='') as f:
            if result.products:
                writer = csv.DictWriter(f, fieldnames=asdict(result.products[0]).keys())
                writer.writeheader()
                for p in result.products:
                    writer.writerow(asdict(p))

        logger.info(f"CSV 리포트 저장: {filepath}")


# =============================================================================
# 스케줄러
# =============================================================================

class DashboardScheduler:
    """정기 분석 스케줄러"""

    def __init__(self, api: CoupangPartnersAPI, analyzer: ProductAnalyzer):
        self.api = api
        self.analyzer = analyzer
        self.reporter = ReportGenerator()
        self.scheduler = BackgroundScheduler()
        self.keywords: list[str] = []

    def set_keywords(self, keywords: list[str]) -> None:
        """모니터링할 키워드 설정"""
        self.keywords = keywords
        logger.info(f"모니터링 키워드 설정: {keywords}")

    def run_analysis(self) -> None:
        """전체 키워드 분석 실행"""
        logger.info("=" * 50)
        logger.info("🔄 정기 분석 시작")

        for keyword in self.keywords:
            try:
                raw_products = self.api.search_products(keyword)
                result = self.analyzer.analyze(keyword, raw_products)

                # 콘솔 출력
                print(self.reporter.generate_console_report(result))

                # 파일 저장
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                self.reporter.generate_json_report(
                    result,
                    f"reports/{keyword}_{timestamp}.json"
                )

                logger.info(f"'{keyword}' 분석 완료")

                # API 레이트 리밋 고려
                time.sleep(1)

            except Exception as e:
                logger.error(f"'{keyword}' 분석 실패: {e}")

        logger.info("✅ 정기 분석 완료")
        logger.info("=" * 50)

    def schedule_daily(self, hour: int = 9, minute: int = 0) -> None:
        """매일 특정 시간에 분석 실행"""
        self.scheduler.add_job(
            self.run_analysis,
            'cron',
            hour=hour,
            minute=minute,
            id='daily_analysis'
        )
        logger.info(f"📅 매일 {hour:02d}:{minute:02d} 분석 예약됨")

    def schedule_interval(self, hours: int = 6) -> None:
        """N시간 간격으로 분석 실행"""
        self.scheduler.add_job(
            self.run_analysis,
            'interval',
            hours=hours,
            id='interval_analysis'
        )
        logger.info(f"⏰ {hours}시간 간격 분석 예약됨")

    def schedule_weekday(self, days: str = "mon-fri", hour: int = 9) -> None:
        """평일 특정 시간에 분석 실행"""
        self.scheduler.add_job(
            self.run_analysis,
            'cron',
            day_of_week=days,
            hour=hour,
            id='weekday_analysis'
        )
        logger.info(f"📅 평일({days}) {hour:02d}:00 분석 예약됨")

    def start(self) -> None:
        """스케줄러 시작"""
        self.scheduler.start()
        logger.info("🚀 스케줄러 시작됨")

    def stop(self) -> None:
        """스케줄러 중지"""
        self.scheduler.shutdown()
        logger.info("🛑 스케줄러 중지됨")


# =============================================================================
# 메인 인터페이스
# =============================================================================

class EditorDashboard:
    """에디터용 통합 대시보드"""

    def __init__(self):
        self.api = CoupangPartnersAPI()
        self.analyzer = ProductAnalyzer(
            min_rating=float(os.getenv("MIN_RATING", "4.0")),
            min_reviews=int(os.getenv("MIN_REVIEWS", "50"))
        )
        self.reporter = ReportGenerator()
        self.scheduler = DashboardScheduler(self.api, self.analyzer)

    def search_and_analyze(
        self,
        keyword: str,
        min_rating: float = None,
        min_reviews: int = None,
        max_price: int = None,
        sort_by: str = "value_score"
    ) -> AnalysisResult:
        """키워드 검색 및 분석"""

        # 임시 필터 설정
        if min_rating:
            self.analyzer.min_rating = min_rating
        if min_reviews:
            self.analyzer.min_reviews = min_reviews
        if max_price:
            self.analyzer.max_price = max_price

        raw_products = self.api.search_products(keyword)
        result = self.analyzer.analyze(keyword, raw_products)

        # 정렬
        result.products = self.analyzer.sort_products(result.products, sort_by)

        return result

    def interactive_mode(self) -> None:
        """인터랙티브 CLI 모드"""
        print("\n" + "═" * 50)
        print("📊 에디터용 상품 분석 대시보드")
        print("═" * 50)

        while True:
            print("\n[메뉴]")
            print("1. 키워드 검색 분석")
            print("2. 분석 조건 설정")
            print("3. 스케줄링 설정")
            print("4. 즉시 분석 실행")
            print("5. 종료")

            choice = input("\n선택: ").strip()

            if choice == "1":
                keyword = input("검색 키워드: ").strip()
                if keyword:
                    result = self.search_and_analyze(keyword)
                    print(self.reporter.generate_console_report(result))

                    save = input("\n파일로 저장? (y/n): ").strip().lower()
                    if save == 'y':
                        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                        self.reporter.generate_json_report(
                            result, f"reports/{keyword}_{timestamp}.json"
                        )
                        self.reporter.generate_csv_report(
                            result, f"reports/{keyword}_{timestamp}.csv"
                        )

            elif choice == "2":
                print("\n[현재 설정]")
                print(f"  최소 평점: {self.analyzer.min_rating}")
                print(f"  최소 리뷰: {self.analyzer.min_reviews}")
                print(f"  최대 가격: {self.analyzer.max_price or '제한없음'}")

                try:
                    rating = input("최소 평점 (Enter=유지): ").strip()
                    if rating:
                        self.analyzer.min_rating = float(rating)

                    reviews = input("최소 리뷰 수 (Enter=유지): ").strip()
                    if reviews:
                        self.analyzer.min_reviews = int(reviews)

                    price = input("최대 가격 (Enter=유지, 0=제한없음): ").strip()
                    if price:
                        self.analyzer.max_price = int(price) if int(price) > 0 else None

                    print("✅ 설정 완료")
                except ValueError:
                    print("❌ 잘못된 입력")

            elif choice == "3":
                keywords = input("모니터링 키워드 (쉼표 구분): ").strip()
                if keywords:
                    self.scheduler.set_keywords([k.strip() for k in keywords.split(",")])

                print("\n[스케줄 옵션]")
                print("1. 매일 특정 시간")
                print("2. N시간 간격")
                print("3. 평일만")

                sched_choice = input("선택: ").strip()

                if sched_choice == "1":
                    hour = int(input("시간 (0-23): "))
                    self.scheduler.schedule_daily(hour=hour)
                elif sched_choice == "2":
                    hours = int(input("간격 (시간): "))
                    self.scheduler.schedule_interval(hours=hours)
                elif sched_choice == "3":
                    hour = int(input("시간 (0-23): "))
                    self.scheduler.schedule_weekday(hour=hour)

                self.scheduler.start()

            elif choice == "4":
                if self.scheduler.keywords:
                    self.scheduler.run_analysis()
                else:
                    print("❌ 먼저 스케줄링 설정에서 키워드를 지정하세요")

            elif choice == "5":
                print("\n👋 종료합니다")
                self.scheduler.stop()
                break

            else:
                print("❌ 잘못된 선택")


# =============================================================================
# 실행
# =============================================================================

def main():
    """메인 함수"""
    import argparse

    parser = argparse.ArgumentParser(description="에디터용 상품 분석 대시보드")
    parser.add_argument("--keyword", "-k", help="검색 키워드")
    parser.add_argument("--min-rating", type=float, default=4.0, help="최소 평점")
    parser.add_argument("--min-reviews", type=int, default=50, help="최소 리뷰 수")
    parser.add_argument("--max-price", type=int, help="최대 가격")
    parser.add_argument("--output", "-o", help="출력 파일 경로")
    parser.add_argument("--schedule", action="store_true", help="스케줄러 모드")
    parser.add_argument("--interactive", "-i", action="store_true", help="인터랙티브 모드")

    args = parser.parse_args()

    dashboard = EditorDashboard()

    if args.interactive:
        dashboard.interactive_mode()

    elif args.keyword:
        result = dashboard.search_and_analyze(
            keyword=args.keyword,
            min_rating=args.min_rating,
            min_reviews=args.min_reviews,
            max_price=args.max_price
        )

        print(dashboard.reporter.generate_console_report(result))

        if args.output:
            if args.output.endswith('.json'):
                dashboard.reporter.generate_json_report(result, args.output)
            elif args.output.endswith('.csv'):
                dashboard.reporter.generate_csv_report(result, args.output)

    else:
        # 기본: 인터랙티브 모드
        dashboard.interactive_mode()


if __name__ == "__main__":
    main()
