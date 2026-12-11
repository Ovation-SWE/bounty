// swift-tools-version:5.10
// The Bounty Mac app. `scripts/build.sh` builds it and wraps it in Bounty.app (notifications need a bundle).
import PackageDescription

let package = Package(
    name: "Bounty",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(
            name: "Bounty",
            path: "Sources/Bounty",
            linkerSettings: [.linkedFramework("Carbon")]
        ),
        .testTarget(name: "BountyTests", dependencies: ["Bounty"], path: "Tests/BountyTests"),
    ]
)
