"""Run from repo root with python -m host.demo_uart."""
from host.hindsight import Hindsight
from tools.hindsight.bench import prog, uart_decode
from tools.hindsight.host import Host


def main():
    model = Host()
    device = Hindsight(model).connect()
    device.load(prog("uart_tx"))
    tx = device.thread(0).start(pins=(0,))
    tx.send(b"Hi!")
    model.tick(18000)
    rec = [1]*18001
    for t, _, v in model.chip.wave:
        rec[t:] = [v]*(len(rec)-t)
    message = bytes(uart_decode(rec,0,60000000/115200))
    assert message == b"Hi!" and not any(tx.flags().values())
    print("Model TX at 115200 baud decoded",message.decode())
    tx.stop()


if __name__ == "__main__":
    main()
