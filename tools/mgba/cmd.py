#!/usr/bin/env python3
'''Send one command to the mGBA bridge and print the reply.'''
import socket
import sys

with socket.create_connection(('127.0.0.1', 8888), timeout=5) as s:
    s.sendall((' '.join(sys.argv[1:]) + '\n').encode())
    data = b''
    while not data.endswith(b'\n'):
        chunk = s.recv(4096)
        if not chunk:
            break
        data += chunk
print(data.decode().strip())
