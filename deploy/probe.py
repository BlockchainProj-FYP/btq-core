import json
import signal
import sys
import threading
import time
import zmq

node_id = sys.argv[1] if len(sys.argv) > 1 else "node1"
out_file = sys.argv[2] if len(sys.argv) > 2 else f"/home/ubuntu/{node_id}_probe.jsonl"

stop_ev = threading.Event()
write_lock = threading.Lock()


def handle_sig(_signum, _frame):
    stop_ev.set()


signal.signal(signal.SIGTERM, handle_sig)
signal.signal(signal.SIGINT, handle_sig)

ctx = zmq.Context()
out_f = open(out_file, "a", buffering=1)


def listen(endpoint, topic_name):
    sock = ctx.socket(zmq.SUB)
    sock.setsockopt(zmq.RCVHWM, 0)
    sock.setsockopt(zmq.RCVTIMEO, 250)
    sock.connect(endpoint)
    sock.setsockopt(zmq.SUBSCRIBE, topic_name.encode("utf-8"))
    last_seq = None
    try:
        while not stop_ev.is_set():
            try:
                topic, body, seq = sock.recv_multipart()
            except zmq.Again:
                continue
            t_ns = time.time_ns()
            s = int.from_bytes(seq, "little")
            t_str = topic.decode("utf-8")
            gap = last_seq is not None and s != last_seq + 1
            last_seq = s
            line = json.dumps({
                "n": node_id,
                "t_ns": t_ns,
                "topic": t_str,
                "id": body.hex(),
                "seq": s,
                "gap": gap,
            }) + "\n"
            with write_lock:
                out_f.write(line)
    finally:
        sock.close(linger=0)


threads = [
    threading.Thread(target=listen, args=("tcp://127.0.0.1:28332", "hashblock"), daemon=True),
    threading.Thread(target=listen, args=("tcp://127.0.0.1:28333", "hashtx"), daemon=True),
]
for t in threads:
    t.start()

while not stop_ev.wait(0.25):
    pass

for t in threads:
    t.join(timeout=1.0)
out_f.close()
ctx.term()