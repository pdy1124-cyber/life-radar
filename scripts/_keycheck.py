#!/usr/bin/env python3
"""공공 API 키 활성 여부 점검(로컬 진단용). 키는 환경변수에서 읽는다."""
import os, sys, urllib.request, urllib.parse

KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
K = urllib.parse.quote_plus(KEY)
OD = urllib.parse.quote_plus(os.environ.get("ODCLOUD_KEY", KEY) or KEY)

tests = {
    "KMA_단기예보": f"https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst?serviceKey={K}&pageNo=1&numOfRows=1&dataType=JSON&base_date=20261203&base_time=0500&nx=60&ny=127",
    "KMA_초단기실황": f"https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getUltraSrtNcst?serviceKey={K}&pageNo=1&numOfRows=1&dataType=JSON&base_date=20261203&base_time=1500&nx=60&ny=127",
    "KMA_특보": f"https://apis.data.go.kr/1360000/WthrWrnInfoService/getWthrWrnList?serviceKey={K}&numOfRows=1&pageNo=1&dataType=JSON&stnId=108",
    "AIRKOREA": f"https://apis.data.go.kr/B552584/ArpltnInforInqireSvc/getCtprvnRltmMesureDnsty?serviceKey={K}&returnType=json&numOfRows=1&pageNo=1&sidoName=%EC%84%9C%EC%9A%B8&ver=1.3",
    "ASTRO_특일": f"https://apis.data.go.kr/B090041/openapi/service/SpcdeInfoService/getRestDeInfo?serviceKey={K}&solYear=2026&numOfRows=1&pageNo=1&_type=json",
    "ASTRO_출몰": f"https://apis.data.go.kr/B090041/openapi/service/RiseSetInfoService/getAreaRiseSetInfo?serviceKey={K}&locdate=20261203&location=%EC%84%9C%EC%9A%B8&_type=json",
    "TOUR_KorService2": f"https://apis.data.go.kr/B551011/KorService2/locationBasedList2?serviceKey={K}&numOfRows=1&pageNo=1&MobileOS=ETC&MobileApp=LifeRadar&_type=json&mapX=127.0&mapY=37.5&radius=1000&contentTypeId=39",
    "RTMS_아파트매매": f"https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev?serviceKey={K}&pageNo=1&numOfRows=1&LAWD_CD=11380&DEAL_YMD=202609&_type=json",
    "BID_나라장터": f"https://apis.data.go.kr/1230000/ad/BidPublicInfoService/getBidPblancListInfoServc?serviceKey={K}&pageNo=1&numOfRows=1&inqryDiv=1&inqryBgnDt=202612010000&inqryEndDt=202612140000&type=json",
    "CUSTOMS_수출입": f"https://apis.data.go.kr/1220000/Itemtrade/getItemtradeList?serviceKey={K}&strtYymm=202510&endYymm=202611&hsSgn=8542&numOfRows=1&pageNo=1",
    "ODCLOUD_청약홈": f"https://api.odcloud.kr/api/ApplyhomeInfoDetailSvc/v1/getAPTLttotPblancDetail?page=1&perPage=1&serviceKey={OD}",
}

for name, url in tests.items():
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "keycheck"}), timeout=25)
        print(f"{name}: OK {r.status} :: {r.read().decode('utf-8', 'replace')[:160].replace(chr(10), ' ')}")
    except Exception as exc:  # noqa: BLE001
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")[:160]
        except Exception:  # noqa: BLE001
            pass
        print(f"{name}: FAIL {exc} :: {body.replace(chr(10), ' ')}")
