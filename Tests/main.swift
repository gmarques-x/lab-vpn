import Foundation

let key = Data(repeating: 0x42, count: 32).base64EncodedString()
let config = "[Interface]\nPrivateKey = \(key)\nAddress = 10.0.0.2/32\n[Peer]\nPublicKey = \(key)\nAllowedIPs = 10.0.0.0/24\nEndpoint = 198.51.100.1:51820"
let validated = try Configuration.validate(config)
precondition(validated.contains("Address = 10.0.0.2/32"))
precondition(Configuration.privateKey(in: validated) == key)
for directive in ["PreUp", "pOsTuP", "PreDown", "PostDown", "SaveConfig", "Table"] {
    precondition((try? Configuration.validate(config.replacingOccurrences(of: "[Peer]", with: "\(directive) = true\n[Peer]"))) == nil)
}
precondition((try? Configuration.validate(config.replacingOccurrences(of: "10.0.0.2/32", with: "-invalid"))) == nil)
precondition((try? Configuration.validate(config.replacingOccurrences(of: "PrivateKey = \(key)", with: ""))) == nil)
let privateKey = try WireGuard.generateKey()
let publicKey = try WireGuard.publicKey(privateKey)
precondition(privateKey != publicKey && Data(base64Encoded: publicKey)?.count == 32)
print("Profile validation and Homebrew key generation passed")

let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
defer { try? FileManager.default.removeItem(at: directory) }
let backup = directory.appendingPathComponent("test.conf.enc")
let encryption = Process()
let fixture = Pipe()
encryption.executableURL = URL(fileURLWithPath: "/usr/bin/openssl")
encryption.arguments = ["enc", "-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-md", "sha256",
                        "-pass", "pass:fixture-only", "-out", backup.path]
encryption.standardInput = fixture
try encryption.run()
try fixture.fileHandleForWriting.write(contentsOf: Data(config.utf8))
try fixture.fileHandleForWriting.close()
encryption.waitUntilExit()
precondition(encryption.terminationStatus == 0)
let restored = try WireGuard.restoreBackup(backup, passphrase: "fixture-only")
precondition(restored == validated)
precondition((try? WireGuard.restoreBackup(backup, passphrase: "incorrect")) == nil)
print("Encrypted backup restore and incorrect passphrase checks passed")

// Dynamic cloud backup directory resolution tests
let fm = FileManager.default
func makeFakeHome() throws -> (home: URL, config: URL) {
    let home = directory.appendingPathComponent("home-\(UUID().uuidString)", isDirectory: true)
    let config = home.appendingPathComponent(".config", isDirectory: true)
    try fm.createDirectory(at: config, withIntermediateDirectories: true)
    return (home, config)
}

// 1. No profile and no cloud dirs -> falls back to home
do {
    let env = try makeFakeHome()
    precondition(WireGuard.backupDirectory(home: env.home, configRoot: env.config).path == env.home.path)
}

// 2. OneDrive fallback when Google Drive dirs are absent
do {
    let env = try makeFakeHome()
    let oneDrive = env.home.appendingPathComponent("OneDrive/lab-vpn", isDirectory: true)
    try fm.createDirectory(at: oneDrive, withIntermediateDirectories: true)
    precondition(WireGuard.backupDirectory(home: env.home, configRoot: env.config).path == oneDrive.path)
}

// 3. Google Drive/My Drive fallback beats OneDrive
do {
    let env = try makeFakeHome()
    let oneDrive = env.home.appendingPathComponent("OneDrive/lab-vpn", isDirectory: true)
    let gdriveNested = env.home.appendingPathComponent("Google Drive/My Drive/lab-vpn", isDirectory: true)
    try fm.createDirectory(at: oneDrive, withIntermediateDirectories: true)
    try fm.createDirectory(at: gdriveNested, withIntermediateDirectories: true)
    precondition(WireGuard.backupDirectory(home: env.home, configRoot: env.config).path == gdriveNested.path)
}

// 4. ~/My Drive/lab-vpn beats Google Drive/My Drive and OneDrive
do {
    let env = try makeFakeHome()
    let myDrive = env.home.appendingPathComponent("My Drive/lab-vpn", isDirectory: true)
    let gdriveNested = env.home.appendingPathComponent("Google Drive/My Drive/lab-vpn", isDirectory: true)
    try fm.createDirectory(at: myDrive, withIntermediateDirectories: true)
    try fm.createDirectory(at: gdriveNested, withIntermediateDirectories: true)
    precondition(WireGuard.backupDirectory(home: env.home, configRoot: env.config).path == myDrive.path)
}

// 5. ~/.config/dotfiles/profile CLOUD_ROOT takes priority over all fallbacks (supports $HOME expansion)
do {
    let env = try makeFakeHome()
    let myDrive = env.home.appendingPathComponent("My Drive/lab-vpn", isDirectory: true)
    let customCloud = env.home.appendingPathComponent("Library/CloudStorage/OneDrive-Work/lab-vpn", isDirectory: true)
    try fm.createDirectory(at: myDrive, withIntermediateDirectories: true)
    try fm.createDirectory(at: customCloud, withIntermediateDirectories: true)
    let profileDir = env.config.appendingPathComponent("dotfiles", isDirectory: true)
    try fm.createDirectory(at: profileDir, withIntermediateDirectories: true)
    let profileText = """
    # dotfiles profile
    PROFILE="pro"
    CLOUD_PROVIDER="onedrive"
    CLOUD_ROOT="$HOME/Library/CloudStorage/OneDrive-Work"
    """
    try profileText.write(to: profileDir.appendingPathComponent("profile"), atomically: true, encoding: .utf8)
    precondition(WireGuard.backupDirectory(home: env.home, configRoot: env.config).path == customCloud.path)
}

// 6. Missing CLOUD_ROOT/lab-vpn falls back to existing fallback dir
do {
    let env = try makeFakeHome()
    let myDrive = env.home.appendingPathComponent("My Drive/lab-vpn", isDirectory: true)
    try fm.createDirectory(at: myDrive, withIntermediateDirectories: true)
    let profileDir = env.config.appendingPathComponent("dotfiles", isDirectory: true)
    try fm.createDirectory(at: profileDir, withIntermediateDirectories: true)
    let profileText = "export CLOUD_ROOT='~/NonExistentCloud'\n"
    try profileText.write(to: profileDir.appendingPathComponent("profile"), atomically: true, encoding: .utf8)
    precondition(WireGuard.backupDirectory(home: env.home, configRoot: env.config).path == myDrive.path)
}
print("Dynamic cloud backup directory resolution checks passed")
