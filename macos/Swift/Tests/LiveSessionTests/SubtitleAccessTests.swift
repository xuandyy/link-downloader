import XCTest
@testable import LiveSession

final class SubtitleAccessTests: XCTestCase {
    func testAccessFailuresExplainWhatToCheckForEachTrack() throws {
        func summary(_ code: String) throws -> String {
            let data = Data(#"{"status":"failed","language":"en","kind":"manual","code":"\#(code)"}"#.utf8)
            return try JSONDecoder().decode(SubtitleResult.self, from: data).summary
        }

        XCTAssertEqual(try summary("access_expired"), "en · 人工字幕获取失败，登录已失效或已退出，请重新登录")
        XCTAssertEqual(try summary("access_denied"), "en · 人工字幕访问受限，请核对账号权限")
        XCTAssertEqual(try summary("fetch_failed"), "en · 人工字幕获取失败，请检查网络与权限")
    }
}
