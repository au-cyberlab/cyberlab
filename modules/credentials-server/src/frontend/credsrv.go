package main

import (
	"crypto/rand"
	"fmt"
	"io"
	"log"
	"math/big"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"sync"
	"time"
)

const page = `<!DOCTYPE html>
<html>
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>CyberLab Event Access</title>
    <style>
      :root {
        --accent-color: #006fe6;
        --accent-hover: #0063ce;
        --accent-click: #0058b5;
        --bg-color: #f9f9f9;
        --fg-color: #000000;
        --err-bg: rgba(255, 0, 0, 0.1);
        --err-border: rgba(255, 0, 0, 0.9);
        --input-border: #a0a0a0;
        --input-color: #ffffff;
      }

      @media (prefers-color-scheme: dark) {
        :root {
          --bg-color: #151515;
          --fg-color: #ffffff;
          --err-border: rgba(255, 0, 0, 0.65);
          --input-border: #494949;
          --input-color: #222222;
        }
      }

      body {
        align-items: center;
        background: var(--bg-color);
        color: var(--fg-color);
        display: flex;
        height: 100vh;
        justify-content: center;
        margin: 0;
        text-align: center;
        width: 100vw;
      }

      body, input, button {
        font-family: sans-serif;
        font-size: 11.5pt;
      }

      h2 {
        font-size: 1.3rem;
      }

      input {
        background: var(--input-color);
        border: 1px solid var(--input-border);
        border-radius: 5px;
        color: var(--fg-color);
        margin: 0.3em auto;
        padding: 0.15em 0.45em;
      }

      input:focus {
        border: 1px solid var(--accent-color);
        outline: 1px solid var(--accent-color) !important;
      }

      label {
        display: inline-block;
        margin-right: 0.3em;
        width: 3.5em;
      }

      button {
        background: var(--accent-color);
        border: none;
        border-radius: 5px;
        color: #ffffff;
        margin: 0.8em auto;
        padding: 0.3em 0.7em;
      }

      button:hover {
        background: var(--accent-hover);
        cursor: pointer;
      }

      button:active {
        background: var(--accent-click);
        cursor: pointer;
      }

      .error {
        background: var(--err-bg);
        border: 1px solid var(--err-border);
        border-radius: 0.2em;
        padding: 0.2em 0.45em;
      }
    </style>
  </head>
  <body>
    <main>
    <h2>CyberLab Event Access</h2>%s
    <form method="post">
      <label for="name">Name:</label>
      <input type="text" id="name" name="name"><br>
      <label for="secret">Secret:</label>
      <input type="password" id="secret" name="secret"><br>
      <button type="submit">Download credentials</button>
    </form>
    </main>
  </body>
</html>
`

const unauthorized = `
    <p class="error">Invalid secret</p>
`

var (
	confs []*os.File
	index int
	mutex sync.Mutex
	pass  string
	users = make(map[string]*os.File)
	hosts = make(map[string]bool)
)

func newPass(n int) string {
	alphabet := "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
	pass := make([]byte, n)

	for i := range pass {
		index, err := rand.Int(rand.Reader, big.NewInt(int64(len(alphabet))))
		if err != nil {
			log.Fatal("cannot generate random password")
		}
		pass[i] = alphabet[index.Int64()]
	}

	return string(pass)
}

func provide(user string) *os.File {
	mutex.Lock()
	defer mutex.Unlock()

	if conf, ok := users[user]; ok {
		return conf
	}
	if index >= len(confs) {
		return nil
	}

	conf := confs[index]
	index++
	users[user] = conf
	return conf
}

func handle(w http.ResponseWriter, r *http.Request) {
	host, _, _ := net.SplitHostPort(r.RemoteAddr)
	log.Printf("[%s]: requested page: %s", host, r.URL.Path)
	if r.Method == http.MethodPost {
		var conf *os.File
		user := r.FormValue("name")
		filename := user + ".conf"
		input := r.FormValue("secret")

		log.Printf("[%s]: specified name: %s", host, user)
		if input == pass {
			conf = provide(user)
			log.Printf("[%s]: login successful, received config", host)
		} else {
			fmt.Fprintf(w, page, unauthorized)
			log.Printf("[%s]: attempted invalid password: %s", host, input)
			return
		}

		if conf == nil {
			log.Fatal("number of users exceeds number of available configs")
		}

		w.Header().Set("Content-Type", "application/octet-stream")
		w.Header().Set("Content-Disposition", fmt.Sprintf(`attachment; filename="%s"`, filename))
		_, err := io.Copy(w, conf)
		if err != nil {
			log.Fatal(err)
		}
		return
	}

	fmt.Fprintf(w, page, "")
}

func openConfs(dir string) ([]*os.File, error) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}

	var files []*os.File
	for _, entry := range entries {
		if entry.IsDir() || filepath.Ext(entry.Name()) != ".conf" {
			continue
		}

		f, err := os.Open(filepath.Join(dir, entry.Name()))
		if err != nil {
			for _, opened := range files {
				opened.Close()
			}
			return nil, err
		}
		files = append(files, f)
	}

	return files, nil
}

func main() {
	var err error
	if len(os.Args) != 2 {
		log.Fatal("usage: credsrv <confs_dir>")
	}

	confs, err = openConfs(os.Args[1])
	if err != nil {
		log.Fatal(err)
	}
	defer func() {
		for _, opened := range confs {
			opened.Close()
		}
	}()

	pass = newPass(48)

	logName := time.Now().Format("20060102_150405") + ".txt"
	logFile, err := os.Create(logName)
	if err != nil {
		log.Fatal(err)
	}
	defer logFile.Close()
	log.SetOutput(io.MultiWriter(os.Stdout, logFile))

	log.Printf("Listening on http://localhost:8080")
	log.Printf("Secret = %s", pass)
	fmt.Print()

	http.HandleFunc("/", handle)
	if err := http.ListenAndServe(":8080", nil); err != nil {
		log.Fatal(err)
	}
}
