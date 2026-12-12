import XCTest

/// The runner's request reader, fed what a caller on the network could send.
/// Run alone: `xcodebuild test … -only-testing:GhosthandRunnerUITests/HTTPRequestTests` (see docs/development.md).
final class HTTPRequestTests: XCTestCase {
    private let token = "secret"

    private func read(_ text: String) -> Incoming {
        HTTPRequest.read(Data(text.utf8), token: token)
    }

    private func status(_ text: String) -> Int? {
        if case .refused(let response) = read(text) { return response.status }
        return nil
    }

    func testAWholeRequestIsRead() throws {
        let incoming = read("POST /tap?fast=1 HTTP/1.1\r\nAuthorization: Bearer secret\r\nContent-Length: 2\r\n\r\n{}")
        guard case .request(let request) = incoming else { return XCTFail("expected a request, got \(incoming)") }
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.path, "/tap")
        XCTAssertEqual(request.query["fast"], "1")
        XCTAssertEqual(request.body, Data("{}".utf8))
    }

    func testAPartialRequestWaits() {
        guard case .incomplete = read("GET /health HTTP/1.1\r\nAuthorization: Bearer secret\r\n") else {
            return XCTFail("headers without their end must wait")
        }
        guard case .incomplete = read("POST /type HTTP/1.1\r\nAuthorization: Bearer secret\r\nContent-Length: 10\r\n\r\n{\"te") else {
            return XCTFail("a body still arriving must wait")
        }
    }

    func testNoTokenIsRefusedBeforeTheBody() {
        // The body never needs to arrive: the caller is turned away on its headers.
        XCTAssertEqual(status("POST /tap HTTP/1.1\r\nContent-Length: 1000\r\n\r\n"), 401)
        XCTAssertEqual(status("POST /tap HTTP/1.1\r\nAuthorization: Bearer wrong\r\n\r\n"), 401)
    }

    func testANegativeLengthIsRefusedInsteadOfCrashing() {
        XCTAssertEqual(status("POST /tap HTTP/1.1\r\nAuthorization: Bearer secret\r\nContent-Length: -1\r\n\r\n"), 400)
    }

    func testALengthThatIsNotANumberIsRefused() {
        XCTAssertEqual(status("POST /tap HTTP/1.1\r\nAuthorization: Bearer secret\r\nContent-Length: lots\r\n\r\n"), 400)
        XCTAssertEqual(status("POST /tap HTTP/1.1\r\nAuthorization: Bearer secret\r\nContent-Length: 99999999999999999999999\r\n\r\n"), 400)
    }

    func testAHugeBodyIsRefusedBeforeItArrives() {
        XCTAssertEqual(status("POST /tap HTTP/1.1\r\nAuthorization: Bearer secret\r\nContent-Length: 2000000000\r\n\r\n"), 413)
    }

    func testEndlessHeadersAreRefused() {
        let padding = String(repeating: "X-Pad: 0123456789\r\n", count: 4000)
        XCTAssertEqual(status("GET /health HTTP/1.1\r\n" + padding), 431)
    }
}
