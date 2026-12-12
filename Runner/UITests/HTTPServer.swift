import Foundation
import Network

struct HTTPRequest {
    let method: String
    let path: String
    let query: [String: String]
    let headers: [String: String]
    let body: Data

    func json() throws -> [String: Any] {
        if body.isEmpty { return [:] }
        guard let object = try JSONSerialization.jsonObject(with: body) as? [String: Any] else {
            throw RunnerError.badRequest("body must be a JSON object")
        }
        return object
    }
}

/// What the bytes a connection has sent so far amount to.
enum Incoming {
    case incomplete               // wait for more bytes
    case refused(HTTPResponse)    // answer this, then close
    case request(HTTPRequest)
}

extension HTTPRequest {
    static let maxHead = 64 * 1024
    static let maxBody = 1 << 20

    /// The request in `buffer` once it is whole. Nothing a caller sends is trusted: sizes are checked
    /// before they are used, and the token as soon as the headers are in, so a caller without it is
    /// turned away before its body is read.
    static func read(_ buffer: Data, token: String) -> Incoming {
        guard let headerEnd = buffer.range(of: Data("\r\n\r\n".utf8)) else {
            return buffer.count > maxHead ? .refused(.error("headers too large", status: 431)) : .incomplete
        }
        guard headerEnd.lowerBound - buffer.startIndex <= maxHead else {
            return .refused(.error("headers too large", status: 431))
        }
        guard let head = String(data: buffer[..<headerEnd.lowerBound], encoding: .utf8) else {
            return .refused(.error("headers must be UTF-8", status: 400))
        }
        let lines = head.components(separatedBy: "\r\n")
        let parts = lines[0].split(separator: " ")
        guard parts.count >= 2 else { return .refused(.error("bad request line", status: 400)) }

        var headers: [String: String] = [:]
        for line in lines.dropFirst() {
            let pair = line.split(separator: ":", maxSplits: 1)
            guard pair.count == 2 else { continue }
            headers[pair[0].lowercased()] = pair[1].trimmingCharacters(in: .whitespaces)
        }
        guard headers["authorization"] == "Bearer \(token)" else {
            return .refused(.error("unauthorized", status: 401))
        }
        guard let contentLength = Int(headers["content-length"] ?? "0"), contentLength >= 0 else {
            return .refused(.error("bad Content-Length", status: 400))
        }
        guard contentLength <= maxBody else { return .refused(.error("body too large", status: 413)) }
        let bodyStart = headerEnd.upperBound
        guard buffer.endIndex - bodyStart >= contentLength else { return .incomplete }

        let components = URLComponents(string: String(parts[1]))
        var query: [String: String] = [:]
        for item in components?.queryItems ?? [] {
            query[item.name] = item.value ?? ""
        }
        return .request(HTTPRequest(
            method: String(parts[0]),
            path: components?.path ?? String(parts[1]),
            query: query,
            headers: headers,
            body: buffer.subdata(in: bodyStart..<(bodyStart + contentLength))
        ))
    }
}

struct HTTPResponse {
    var status: Int
    var contentType: String
    var body: Data

    static func json(_ object: Any, status: Int = 200) -> HTTPResponse {
        let data = (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8)
        return HTTPResponse(status: status, contentType: "application/json", body: data)
    }

    static func error(_ message: String, status: Int) -> HTTPResponse {
        json(["error": message], status: status)
    }

    func serialized() -> Data {
        let reason = [200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found",
                      413: "Payload Too Large", 431: "Request Header Fields Too Large",
                      500: "Internal Server Error"][status] ?? "Error"
        var data = Data("HTTP/1.1 \(status) \(reason)\r\nContent-Type: \(contentType)\r\nContent-Length: \(body.count)\r\nConnection: close\r\n\r\n".utf8)
        data.append(body)
        return data
    }
}

/// Set once a connection has been answered. Only touched on the server's queue.
private final class Answered {
    var value = false
}

/// Minimal HTTP/1.1 server: one request per connection, handled on the main queue.
/// Every request must carry the bearer token the host generated. On the simulator the
/// listener also refuses other machines; a real iPhone stays reachable through the
/// CoreDevice tunnel, which is why the token is what closes that path.
final class HTTPServer {
    private let listener: NWListener
    private let queue = DispatchQueue(label: "ghosthand.runner.http")
    private let token: String
    private let loopbackOnly: Bool
    private let handler: (HTTPRequest) -> HTTPResponse
    /// A connection that has not sent a whole request by then is closed, so it cannot hold the runner.
    static let requestSeconds = 10.0

    init(port: UInt16, token: String, loopbackOnly: Bool, handler: @escaping (HTTPRequest) -> HTTPResponse) throws {
        if token.isEmpty { throw RunnerError.badRequest("missing runner token") }
        let parameters = NWParameters.tcp
        parameters.allowLocalEndpointReuse = true
        guard let nwPort = NWEndpoint.Port(rawValue: port) else {
            throw RunnerError.badRequest("invalid port \(port)")
        }
        listener = try NWListener(using: parameters, on: nwPort)
        self.token = token
        self.loopbackOnly = loopbackOnly
        self.handler = handler
    }

    func start() {
        listener.newConnectionHandler = { [weak self] connection in
            guard let self else { return }
            // `acceptLocalOnly` also rejects the Mac's own loopback connections to the simulator.
            if self.loopbackOnly && !Self.isLoopback(connection.endpoint) {
                connection.cancel()
                return
            }
            let answered = Answered()
            connection.start(queue: self.queue)
            self.queue.asyncAfter(deadline: .now() + Self.requestSeconds) {
                if !answered.value { connection.cancel() }
            }
            self.receive(on: connection, buffer: Data(), answered: answered)
        }
        listener.start(queue: queue)
    }

    func stop() {
        listener.cancel()
    }

    private static func isLoopback(_ endpoint: NWEndpoint) -> Bool {
        guard case .hostPort(let host, _) = endpoint else { return false }
        switch host {
        case .ipv4(let address): return address.isLoopback
        case .ipv6(let address): return address.isLoopback || address.asIPv4?.isLoopback == true
        default: return false
        }
    }

    private func receive(on connection: NWConnection, buffer: Data, answered: Answered) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 1 << 20) { [weak self] data, _, isComplete, error in
            guard let self else { return }
            var buffer = buffer
            if let data { buffer.append(data) }

            switch HTTPRequest.read(buffer, token: self.token) {
            case .request(let request):
                answered.value = true
                var response = HTTPResponse.error("no response", status: 500)
                DispatchQueue.main.sync { response = self.handler(request) }
                Self.reply(response, on: connection)
            case .refused(let response):
                answered.value = true
                Self.reply(response, on: connection)
            case .incomplete:
                if isComplete || error != nil {
                    connection.cancel()
                } else {
                    self.receive(on: connection, buffer: buffer, answered: answered)
                }
            }
        }
    }

    private static func reply(_ response: HTTPResponse, on connection: NWConnection) {
        connection.send(content: response.serialized(), completion: .contentProcessed { _ in
            connection.cancel()
        })
    }
}
