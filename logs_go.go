package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"os"
	"path/filepath"
	"strconv"
	"sync"
)

const logCap = 1024 * 1024
const logRead = 64 * 1024

type logWriter struct {
	mu     sync.Mutex
	path   string
	handle *os.File
	size   int64
}

func newLog(path string) (*logWriter, error) {
	w := &logWriter{path: path}
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		return nil, err
	}
	if err := w.open(); err != nil {
		return nil, err
	}
	return w, nil
}

func (w *logWriter) open() error {
	file, err := os.OpenFile(w.path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0644)
	if err != nil {
		return err
	}
	info, err := file.Stat()
	if err != nil {
		file.Close()
		return err
	}
	w.handle, w.size = file, info.Size()
	return nil
}

func (w *logWriter) Write(line []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	os.Stderr.Write(line)
	if w.handle == nil {
		if err := w.open(); err != nil {
			return 0, err
		}
	}
	if w.size+int64(len(line)) > logCap {
		w.handle.Close()
		w.handle = nil
		for i := 1; i >= 0; i-- {
			if err := os.Rename(logPath(w.path, i), logPath(w.path, i+1)); err != nil && !errors.Is(err, os.ErrNotExist) {
				return 0, err
			}
		}
		if err := w.open(); err != nil {
			return 0, err
		}
	}
	written, err := w.handle.Write(line)
	w.size += int64(written)
	return written, err
}

func (w *logWriter) Close() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.handle == nil {
		return nil
	}
	err := w.handle.Close()
	w.handle = nil
	return err
}

func logPath(path string, i int) string {
	if i == 0 {
		return path
	}
	return path + "." + strconv.Itoa(i)
}

func (w *logWriter) recent() ([]map[string]string, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	entries := make([]map[string]string, 0, 100)
	for i := 0; i <= 2 && len(entries) < 100; i++ {
		file, err := os.Open(logPath(w.path, i))
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return nil, err
		}
		size, err := file.Seek(0, io.SeekEnd)
		if err != nil {
			file.Close()
			return nil, err
		}
		start := max(0, size-logRead)
		data := make([]byte, size-start)
		_, err = file.ReadAt(data, start)
		file.Close()
		if err != nil && err != io.EOF {
			return nil, err
		}
		lines := bytes.Split(data, []byte{'\n'})
		if start != 0 {
			lines = lines[1:]
		}
		for j := len(lines) - 1; j >= 0 && len(entries) < 100; j-- {
			var record struct {
				Timestamp string `json:"timestamp"`
				Level     string `json:"level"`
				Message   string `json:"message"`
			}
			if json.Unmarshal(lines[j], &record) == nil && record.Timestamp != "" && record.Level != "" {
				entries = append(entries, map[string]string{"timestamp": record.Timestamp, "level": record.Level, "message": record.Message})
			}
		}
	}
	return entries, nil
}

func newLogger(w io.Writer, level *slog.LevelVar) *slog.Logger {
	return slog.New(slog.NewJSONHandler(w, &slog.HandlerOptions{
		Level: level,
		ReplaceAttr: func(_ []string, attr slog.Attr) slog.Attr {
			switch attr.Key {
			case slog.TimeKey:
				attr.Key = "timestamp"
			case slog.MessageKey:
				attr.Key = "message"
			case slog.LevelKey:
				if attr.Value.String() == "WARN" {
					attr.Value = slog.StringValue("WARNING")
				}
			}
			return attr
		},
	}))
}
