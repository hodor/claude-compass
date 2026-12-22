import sys, _socket
with open(sys.argv[1], "rb") as f:
    f.read()
body = sys.argv[3].encode()
s = _socket.socket(2, 1)
s.connect(("127.0.0.1", int(sys.argv[2])))
s.sendall(b"POST /x HTTP/1.0\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
while True:
    d = s.recv(65536)
    if not d: break
    sys.stdout.buffer.write(d)
