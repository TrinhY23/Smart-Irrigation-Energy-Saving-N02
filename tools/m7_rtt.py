"""N02 application ACK RTT, based on TH3 perf_counter method.
Run with continuous firmware, wet soil, no concurrent command publishers.
ACK has no command ID: matching is by expected state and one outstanding command.
"""
import argparse
import csv
import json
import statistics
import threading
import time
import uuid
import paho.mqtt.client as mqtt

STATUS = 'ce339/N02/status'
CMD = 'ce339/N02/cmd'

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('-n', type=int, default=20)
    p.add_argument('--timeout', type=float, default=10)
    p.add_argument('--gap', type=float, default=1)
    p.add_argument('--csv', default='m7_rtt.csv')
    p.add_argument('--broker', default='broker.hivemq.com')
    p.add_argument('--confirm', action='store_true', help='Confirm exclusive test; sends MANUAL OFF commands')
    a = p.parse_args()
    if not a.confirm or a.n < 1 or a.timeout <= 0 or a.gap < 0:
        p.error('Use --confirm with positive n/timeout and nonnegative gap')
    ready, ack = threading.Event(), threading.Event()
    lock = threading.Lock()
    pending = None
    result = None
    cli = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='N02_m7_'+uuid.uuid4().hex[:10])
    def on_connect(c,u,flags,reason,props):
        if reason == 0:
            c.subscribe(STATUS, qos=0)
    def on_subscribe(c,u,mid,reasons,props):
        if reasons and not any(r.is_failure for r in reasons):
            ready.set()
    def on_disconnect(c,u,flags,reason,props):
        ready.clear()
    def on_message(c,u,msg):
        nonlocal result
        t = time.perf_counter()
        try:
            d = json.loads(msg.payload)
        except (ValueError, UnicodeError):
            return
        if not isinstance(d,dict) or msg.retain or d.get('state') != 'ack' or d.get('mode') != 'MANUAL' or d.get('pump') != 0:
            return
        with lock:
            if pending is not None and result is None:
                result = ((t-pending)*1000, d.get('uptime_ms',''))
                ack.set()
    cli.on_connect, cli.on_subscribe = on_connect, on_subscribe
    cli.on_disconnect, cli.on_message = on_disconnect, on_message
    values = []
    cli.connect(a.broker,1883,60)
    cli.loop_start()
    try:
        if not ready.wait(15):
            raise RuntimeError('No successful SUBACK')
        with open(a.csv,'w',newline='',encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['sample','cmd_ts_ms','pump','mode','result','rtt_ms','ack_uptime_ms'])
            for i in range(1,a.n+1):
                if not ready.is_set():
                    print('Disconnected; stopping test.'); break
                ts = time.time_ns()//1000000
                payload = json.dumps(dict(pump=0,mode='MANUAL',ts=ts))
                with lock:
                    ack.clear(); result=None; pending=time.perf_counter()
                info = cli.publish(CMD,payload,qos=1,retain=False)
                arrived = info.rc == mqtt.MQTT_ERR_SUCCESS and ack.wait(a.timeout)
                with lock:
                    r = result if arrived else None
                    pending=None
                if r is None:
                    w.writerow([i,ts,0,'MANUAL','NO_ACK','','']); f.flush()
                    print(f'{i}: NO_ACK; stop to avoid matching delayed ACK to next command.')
                    break
                values.append(r[0]); w.writerow([i,ts,0,'MANUAL','ACK',f'{r[0]:.3f}',r[1]]); f.flush()
                print(f'{i}/{a.n}: ACK {r[0]:.3f} ms')
                time.sleep(a.gap)
    finally:
        cli.disconnect(); cli.loop_stop()
    print(f'ACK samples: {len(values)}/{a.n} requested; CSV: {a.csv}')
    if values:
        s=sorted(values)
        print(f'Mean={statistics.mean(s):.3f} ms; median={statistics.median(s):.3f} ms; p95={s[round(.95*(len(s)-1))]:.3f} ms; population SD={statistics.pstdev(s):.3f} ms')
    print('Device left in MANUAL OFF if command succeeded. Restore AUTO manually with wet soil.')
    return 0 if len(values)==a.n else 1

if __name__ == '__main__':
    raise SystemExit(main())
