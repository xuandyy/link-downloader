import XCTest
import LiveSession

extension WindowSessionTests {
    @MainActor
    func testVerificationCanLoseEstimateAndSavingWaitsForReceipt() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        if number == 1:
            send(event='task', taskId=tid, status='progress', stage='verifying', progress=1, post=.3)
        elif number == 2:
            send(event='task', taskId='1', status='progress', stage='verifying', progress=1, post=None)
        else:
            send(event='task', taskId='1', status='progress', stage='saving', progress=1, post=1)
        active.add(tid)
        """)
        s.input = "http://127.0.0.1/A"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.tasks.first?.post == 0.3 }
        XCTAssertTrue(try XCTUnwrap(s.tasks.first).canCancel)
        s.input = "http://127.0.0.1/B"
        s.parse()
        try await waitFor { !s.parsing }
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.tasks.last?.post == nil }
        let card = try XCTUnwrap(s.cards.first)
        s.select(card, formatID: "a")
        s.download(try XCTUnwrap(s.cards.first))
        try await waitFor { s.tasks.last?.stage == "saving" }
        let saving = try XCTUnwrap(s.tasks.last)
        XCTAssertTrue(saving.active)
        XCTAssertFalse(saving.canCancel)
        XCTAssertNil(saving.path)
        XCTAssertNil(saving.post)
    }
}

extension WindowSessionTests {
    @MainActor
    func testFailureAdviceWhitelistsDetailsWithoutOverridingUnknownOutcome() async throws {
        let s = try await session("""
        send(id=id, result=dict(taskId=tid))
        detail = ['transfer', 'decode', 'duration', 'changed', 'unknown', '/secret', 'duration'][number-1]
        code = 'unknown_outcome' if number == 7 else 'invalid_media'
        send(event='task', taskId=tid, status='failed', code=code, detail=detail)
        """)
        for (index, reason) in ["传输", "解码", "时长", "变化", "未知", "未通过核验", "未知"].enumerated() {
            s.input = "http://127.0.0.1/\(index)"
            s.parse()
            try await waitFor { !s.parsing }
            s.download(try XCTUnwrap(s.cards.first))
            try await waitFor { s.activeCount == 0 }
            let task = try XCTUnwrap(s.tasks.first)
            XCTAssertTrue(task.message.contains(reason))
            XCTAssertFalse(task.message.contains("/secret"))
            if reason == "未知" {
                XCTAssertEqual(task.status, .unknown)
                XCTAssertFalse(task.canRetry)
            }
        }
    }
}
