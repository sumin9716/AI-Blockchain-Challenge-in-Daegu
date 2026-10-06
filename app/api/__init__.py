"""HTTP 층. 경로·입력 검사·상태 코드·쿠키만 맡고, 업무 규칙은 app/services, 체인·기관 키는 app/world.py 가 한다.

- guards.py  Host 허용 목록 · Origin 검사 · 기존 /api/* 루프백 전용 · 보안 헤더 · Cache-Control (미들웨어)
- deps.py    World · 세션 의존성(citizen_session · admin_role(*roles) · pos_session) · client_key · 쿠키
- demo.py    기존 /api/* 17개(/demo 전용, 경로·응답 그대로)
- citizen.py /api/citizen/*   admin.py /api/admin/*   pos.py /api/pos/*
- stubs.py   서비스 함수 찾기 + 서비스가 아직 없을 때만 쓰는 계약 모양의 임시 응답
"""
