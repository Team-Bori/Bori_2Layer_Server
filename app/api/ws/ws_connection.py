from starlette.websockets import WebSocket


async def grade_handler(websocket: WebSocket):
    await websocket.accept()
    reference = None

    while True:
        data = await websocket.receive_json()  # JSON 자동 파싱

        if data['type'] == 'START':
            reference = data['referenceLandmarks']

        elif data['type'] == 'LANDMARKS':
            accuracy = verify(data['data'], reference)
            await websocket.send_json({          # JSON 자동 변환
                'type': 'FEEDBACK',
                'accuracy': accuracy
            })
