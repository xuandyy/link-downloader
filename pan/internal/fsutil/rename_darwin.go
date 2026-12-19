package fsutil

import (
	"os"

	"golang.org/x/sys/unix"
)

// RenameNew 由文件系统原子地检查目标并改名。不支持时保留源文件，
// 避免先检查再普通改名覆盖同时出现的文件。
func RenameNew(src, dst string) error {
	if err := unix.RenamexNp(src, dst, unix.RENAME_EXCL); err != nil {
		return &os.LinkError{Op: "rename", Old: src, New: dst, Err: err}
	}
	return nil
}
