"""듀얼 CDP 연습용 콘솔 앱. 실제 소리 없이 두 덱의 상태만 다룬다."""


def create_deck(playlist):
    # 호출할 때마다 새 딕셔너리를 만든다. 처음에는 첫 곡이 선택되어 있다.
    return {
        "playlist": playlist,
        "selected_song": playlist[0],
        "is_playing": False,
    }


def select_song(deck, number):
    # 화면의 1번 곡은 파이썬 리스트의 0번 항목이다.
    if not 1 <= number <= len(deck["playlist"]):
        print("목록에 없는 곡 번호입니다.")
        return

    deck["selected_song"] = deck["playlist"][number - 1]
    stop(deck)  # 곡을 선택한 뒤에는 재생 명령을 기다린다.


def play(deck):
    deck["is_playing"] = True


def stop(deck):
    # 선택한 곡은 그대로 두고, 전달받은 덱의 재생 상태만 바꾼다.
    deck["is_playing"] = False


def show_status(deck_a, deck_b):
    for name, deck in [("A", deck_a), ("B", deck_b)]:
        state = "재생 중" if deck["is_playing"] else "정지"
        print(f"{name} 덱 | {deck['selected_song']} | {state}")


def run_demo(deck_a, deck_b):
    print("[1] A 재생")
    play(deck_a)
    show_status(deck_a, deck_b)
    original_song = deck_a["selected_song"]

    # assert 뒤의 조건이 거짓이면 해당 줄에서 테스트가 실패한다.
    print("\n[2] B 재생")
    play(deck_b)
    show_status(deck_a, deck_b)
    assert deck_b["is_playing"], "B가 재생되지 않았습니다."
    assert deck_a["is_playing"], "B 재생 후 A가 멈췄습니다."
    assert deck_a["selected_song"] == original_song, "B 재생 후 A의 곡이 바뀌었습니다."

    print("\n[3] B 정지")
    stop(deck_b)
    show_status(deck_a, deck_b)
    assert not deck_b["is_playing"], "B가 멈추지 않았습니다."
    assert deck_a["is_playing"], "B 정지 후 A가 멈췄습니다."
    assert deck_a["selected_song"] == original_song, "B 정지 후 A의 곡이 바뀌었습니다."
    print("\n테스트 통과! B 재생과 정지 후에도 A가 같은 곡을 재생 중입니다.")


def run_console(deck_a, deck_b):
    decks = {"A": deck_a, "B": deck_b}
    print("\n데모에 이어 직접 조작해 보세요.")
    for name, deck in decks.items():
        print(f"\n{name} 덱 재생 목록")
        for number, title in enumerate(deck["playlist"], start=1):
            print(f"  {number}. {title}")

    print("\n예시 명령  A 2 (2번 곡 선택) / A 재생 / B 정지 / 종료")
    while True:
        try:
            command = input("\n명령 > ").strip()
        except EOFError:
            return
        if command == "종료":
            return

        parts = command.split()
        if len(parts) != 2 or parts[0].upper() not in decks:
            print("덱과 명령을 띄어 써 주세요. 예) B 3 또는 A 재생")
            continue

        deck = decks[parts[0].upper()]
        action = parts[1]
        if action == "재생":
            play(deck)
        elif action == "정지":
            stop(deck)
        elif action.isdecimal() and len(action) == 1:
            select_song(deck, int(action))
        else:
            print("곡 번호(1~3), 재생, 정지 중 하나를 입력하세요.")

        show_status(deck_a, deck_b)


if __name__ == "__main__":
    deck_a = create_deck(["새벽 산책", "파란 신호등", "종이비행기"])
    deck_b = create_deck(["여름 소나기", "별빛 열차", "오후 네 시"])

    run_demo(deck_a, deck_b)
    run_console(deck_a, deck_b)
