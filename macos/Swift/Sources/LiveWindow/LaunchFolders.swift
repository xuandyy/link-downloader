import Foundation

struct LaunchFolders {
    let library: URL
    let downloads: URL?
    let samples: Bool

    init(bundleID: String?, downloads: URL?, temporary: URL = .temporaryDirectory,
         support: URL = .applicationSupportDirectory) throws {
        let temp = temporary.resolvingSymlinksInPath()
        let invalid = Launcher.MissingResource(name: "资料目录")
        if let id = bundleID, id.contains(".acceptance.") {
            guard id.utf8.count <= 200, !id.contains("/"), !id.contains("\0") else { throw invalid }
            library = temp.appendingPathComponent(id, isDirectory: true)
            let folder = temp.appendingPathComponent(id + ".downloads", isDirectory: true)
            var info = stat()
            guard mkdir(folder.path, 0o700) == 0 || errno == EEXIST,
                  lstat(folder.path, &info) == 0, info.st_mode & S_IFMT == S_IFDIR,
                  info.st_uid == getuid(), info.st_mode & 0o077 == 0 else { throw invalid }
            self.downloads = downloads ?? folder
            samples = true
        } else if let downloads {
            library = downloads.resolvingSymlinksInPath().appendingPathComponent(".vd-development", isDirectory: true)
            self.downloads = downloads
            samples = true
        } else if bundleID == "io.github.xuandyy.LinkDownloader" {
            library = support.resolvingSymlinksInPath().appendingPathComponent("io.github.xuandyy.LinkDownloader",
                                                                            isDirectory: true)
            self.downloads = nil
            samples = false
        } else {
            library = temp.appendingPathComponent(UUID().uuidString, isDirectory: true)
            self.downloads = nil
            samples = false
        }
    }
}
