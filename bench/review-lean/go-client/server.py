import socket,sys
s=socket.socket(); s.bind(("127.0.0.1",0)); s.listen(64); print(s.getsockname()[1],flush=True)
while True:
    c,_=s.accept(); c.recv(65536); c.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\n{}"); c.close()
