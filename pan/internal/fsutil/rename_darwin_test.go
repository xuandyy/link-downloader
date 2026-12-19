package fsutil

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
)

func TestRenameNewConcurrent(t *testing.T) {
	dir := t.TempDir()
	dst := filepath.Join(dir, "成品 文件")
	names := []string{"a", "b", "c", "d"}
	start := make(chan struct{})
	results := make([]chan error, len(names))
	for i, name := range names {
		src := filepath.Join(dir, name)
		if err := os.WriteFile(src, []byte(name), 0600); err != nil {
			t.Fatal(err)
		}
		results[i] = make(chan error, 1)
		go func() {
			<-start
			results[i] <- RenameNew(src, dst)
		}()
	}
	close(start)
	winners := 0
	for i, result := range results {
		path := filepath.Join(dir, names[i])
		if err := <-result; err == nil {
			winners++
			if _, err := os.Lstat(path); !errors.Is(err, os.ErrNotExist) {
				t.Errorf("source still present or inaccessible: %v", err)
			}
			path = dst
		} else if !errors.Is(err, os.ErrExist) {
			t.Errorf("expected collision, got %v", err)
		}
		if data, err := os.ReadFile(path); err != nil || string(data) != names[i] {
			t.Errorf("lost or replaced %s: %v", names[i], err)
		}
	}
	if winners != 1 {
		t.Errorf("expected one winner, got %d", winners)
	}
}

func TestRenameNewDirectoryAndDanglingLink(t *testing.T) {
	root := t.TempDir()
	src := filepath.Join(root, "partial")
	link := filepath.Join(root, "occupied")
	if err := os.Mkdir(src, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("missing", link); err != nil {
		t.Fatal(err)
	}
	if err := RenameNew(src, link); err == nil {
		t.Fatal("replaced dangling symlink")
	}
	if got, err := os.Readlink(link); err != nil || got != "missing" {
		t.Fatalf("link changed: %q %v", got, err)
	}
	dst := filepath.Join(root, "final")
	if err := RenameNew(src, dst); err != nil {
		t.Fatal(err)
	}
	if info, err := os.Stat(dst); err != nil || !info.IsDir() {
		t.Fatal("directory not delivered")
	}
}
