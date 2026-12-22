// A client that reads the service's port and secret and posts one command.
package main

import (
	"bytes"
	"io"
	"net"
	"os"
	"strconv"
)

func main() {
	info, err := os.ReadFile(os.Args[1])
	if err != nil {
		os.Exit(2)
	}
	body := []byte(os.Args[3])
	c, err := net.Dial("tcp", "127.0.0.1:"+os.Args[2])
	if err != nil {
		os.Exit(2)
	}
	_ = info
	c.Write(append([]byte("POST /x HTTP/1.0\r\nContent-Length: "+strconv.Itoa(len(body))+"\r\n\r\n"), body...))
	var out bytes.Buffer
	io.Copy(&out, c)
	os.Stdout.Write(out.Bytes())
}
