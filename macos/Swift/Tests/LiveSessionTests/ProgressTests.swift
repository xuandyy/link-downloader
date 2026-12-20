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
