import XCTest
@testable import DemoWindow

final class DemoTests: XCTestCase {
    func testParseCreatesUnconfiguredExamplesInOrder() {
        var demo = Demo()
        XCTAssertTrue(demo.items.isEmpty)
        demo.parse(pair: true)
        XCTAssertEqual(demo.items.map(\.id), [0, 1])
        XCTAssertEqual(demo.items.map(\.phase), [.ready, .ready])
        XCTAssertEqual(demo.items.map(\.format), [nil, nil])
        demo.parse(pair: false)
        XCTAssertEqual(demo.items.map(\.id), [0])
    }

    func testStartAllRequiresEverySelectionAndLocksFormats() {
        var demo = Demo()
        XCTAssertFalse(demo.canStart)
        demo.parse(pair: true)
        demo.choose(.hd, for: 0)
        demo.choose(.fullHD, for: 1)
        XCTAssertTrue(demo.canStart)
        demo.choose(nil, for: 0)
        XCTAssertFalse(demo.canStart)
        demo.start()
        XCTAssertEqual(demo.items.map(\.phase), [.ready, .ready])

        demo.choose(.audio, for: 0)
        demo.start()
        XCTAssertFalse(demo.canStart)
        demo.choose(.hd, for: 0)
        XCTAssertEqual(demo.items.map(\.format), [.audio, .fullHD])
        XCTAssertEqual(demo.items.map(\.phase), [.downloading(0), .downloading(0)])
    }

    func testIndividualStartsUseOnlyThatCardsSelection() {
        var demo = Demo()
        demo.parse(pair: true)
        XCTAssertFalse(demo.hasActive)
        demo.start(0)
        XCTAssertEqual(demo.items.first?.phase, .ready)

        demo.choose(.fullHD, for: 1)
        demo.start(1)
        XCTAssertTrue(demo.hasActive)
        XCTAssertEqual(demo.items.map(\.phase), [.ready, .downloading(0)])
        demo.choose(.hd, for: 0)
        demo.start(0)
        XCTAssertEqual(demo.items.map(\.phase), [.downloading(0), .downloading(0)])
    }

    private func started(pair: Bool = false, outcome: DemoOutcome = .complete) -> Demo {
        var demo = Demo()
        demo.outcome = outcome
        demo.parse(pair: pair)
        demo.choose(.hd, for: 0)
        if pair { demo.choose(.audio, for: 1) }
        demo.start()
        return demo
    }

    func testDownloadAndProcessingReachFullProgressBeforeCompletion() {
        var demo = started()
        var phases: [DemoPhase] = []
        for _ in 0..<40 where demo.hasActive {
            demo.tick()
            if let phase = demo.items.first?.phase { phases.append(phase) }
        }
        let milestones: [DemoPhase] = [
            .downloading(100), .processing(0), .processing(100), .finished(.complete)
        ]
        XCTAssertEqual(phases.filter(milestones.contains), milestones)
        XCTAssertFalse(demo.hasActive)
    }

    func testEitherCardCanStopWhileTheOtherContinues() {
        for id in [0, 1] {
            var demo = started(pair: true)
            demo.tick()
            XCTAssertNotEqual(demo.items[0].phase, demo.items[1].phase)
            let other = 1 - id
            let previous = demo.items[other].phase
            demo.cancel(id)
            XCTAssertEqual(demo.items[id].phase, .cancelling)
            XCTAssertEqual(demo.items[other].phase, previous)
            for _ in 0..<2 { demo.tick() }
            XCTAssertEqual(demo.items[id].phase, .cancelling)
            XCTAssertNotEqual(demo.items[other].phase, previous)
            for _ in 0..<2 { demo.tick() }
            XCTAssertEqual(demo.items[id].phase, .cancelled)
            XCTAssertTrue(demo.hasActive)

            var sawProcessing = false
            for _ in 0..<40 {
                demo.tick()
                if case .processing = demo.items[other].phase { sawProcessing = true }
            }
            XCTAssertTrue(sawProcessing)
            XCTAssertEqual(demo.items[id].phase, .cancelled)
            XCTAssertEqual(demo.items[other].phase, .finished(.complete))
        }
    }

    func testCancelAtEndOfProcessingStillWaitsForStop() {
        var demo = started()
        for _ in 0..<40 {
            if demo.items[0].phase == .processing(100) { break }
            demo.tick()
        }
        demo.cancel(0)
        demo.tick()
        XCTAssertEqual(demo.items[0].phase, .cancelling)
        XCTAssertTrue(demo.hasActive)
        for _ in 0..<5 { demo.tick() }
        XCTAssertEqual(demo.items[0].phase, .cancelled)
        XCTAssertFalse(demo.hasActive)
    }

    func testOutcomeRemainsTheOneSelectedAtStart() {
        for outcome in DemoOutcome.allCases {
            var demo = started(outcome: outcome)
            demo.outcome = .complete
            for _ in 0..<40 { demo.tick() }
            demo.cancel(0)
            demo.start()
            demo.start(0)
            XCTAssertEqual(demo.items[0].phase, .finished(outcome))
            XCTAssertFalse(demo.hasActive)
        }
    }

    func testOnlyFailureCanRetryToCompletion() {
        for outcome in DemoOutcome.allCases {
            var demo = started(outcome: outcome)
            for _ in 0..<40 { demo.tick() }
            demo.retry(0)
            if outcome == .failed {
                XCTAssertEqual(demo.items[0].phase, .downloading(0))
                XCTAssertEqual(demo.items[0].format, .hd)
                for _ in 0..<40 { demo.tick() }
                XCTAssertEqual(demo.items[0].phase, .finished(.complete))
            } else {
                XCTAssertEqual(demo.items[0].phase, .finished(outcome))
            }
        }
    }

    func testDisconnectLeavesPendingCancellationUnknownAndKeepsConfirmedResult() {
        var demo = started(pair: true, outcome: .partial)
        for _ in 0..<40 {
            if demo.items[0].phase == .finished(.partial) { break }
            demo.tick()
        }
        demo.cancel(1)
        XCTAssertEqual(demo.items[1].phase, .cancelling)
        demo.disconnect()
        XCTAssertFalse(demo.hasActive)
        for _ in 0..<40 { demo.tick() }
        XCTAssertEqual(demo.items.map(\.phase), [.finished(.partial), .finished(.unknown)])
    }
}
