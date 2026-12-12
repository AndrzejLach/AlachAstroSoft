import AppKit
import SwiftUI

/// The app's side of the command-line features (service/extras_api.py, ux-audit F22).
@MainActor enum Extras {
    /// File → Import WinJUPOS Measurements…: .ims files in a folder become this app's measurements.
    static func importWinJUPOS(_ app: AppModel) {
        guard let f = chooseFolder(prompt: "Import") else { return }
        Task {
            struct R: Decodable { let imported: Int; let files: [String]; let skipped: [String] }
            let alert = NSAlert()
            do {
                let r: R = try await app.service.postJSON("api/winjupos/import", ["folder": .string(f)], snake: false)
                alert.messageText = r.imported == 0 ? "No WinJUPOS measurements imported" : "\(r.imported) WinJUPOS measurement\(r.imported == 1 ? "" : "s") imported"
                alert.informativeText = r.skipped.isEmpty
                    ? "They are in the folder's measurements/ and show in Measure as fixed by hand."
                    : "Skipped:\n" + r.skipped.prefix(8).joined(separator: "\n") + (r.skipped.count > 8 ? "\n…" : "")
                if r.imported > 0 {
                    await app.session.open(f)
                    app.select(.measure)
                }
            } catch {
                alert.alertStyle = .warning
                alert.messageText = "Import failed"
                alert.informativeText = error.localizedDescription
            }
            alert.runModal()
        }
    }
}

/// Simulation → Use my own reference map…: an equirectangular picture, its planet and convention.
struct OwnMapSheet: View {
    let service: DerotService
    var planet: String
    var done: (String?) -> Void
    @State private var picture: String?
    @State private var system = "III"
    @State private var lonIncreasing = "left"
    @State private var lonLeft = 360.0
    @State private var epoch = ""
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        Form {
            Section {
                Text("A map you made elsewhere (WinJUPOS, another program, a published map) as a reference map: longitude across, latitude up, the whole planet.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
            LabeledContent("Picture") {
                HStack {
                    Text(picture.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "none").lineLimit(1).truncationMode(.middle)
                    Button("Choose…") { picture = chooseFile(types: ["png", "jpg", "jpeg", "tif", "tiff"]) }
                }
            }
            LabeledContent("Planet") { Text(planet.capitalized) }
            TextField("Longitude system", text: $system).help("The system of the map's longitude numbers, e.g. II or III")
            Picker("Longitude grows to the", selection: $lonIncreasing) {
                Text("Left (west longitudes, usual)").tag("left"); Text("Right").tag("right")
            }
            LabeledContent("Longitude at the left edge") {
                TextField("", value: $lonLeft, format: .number).frame(width: 70).multilineTextAlignment(.trailing)
            }
            TextField("Date of the observations (UT, optional)", text: $epoch, prompt: Text("2026-11-08T20:45"))
            if let e = error { Text(e).foregroundStyle(Theme.err).font(.callout) }
            HStack {
                Spacer()
                Button("Cancel") { done(nil) }.keyboardShortcut(.cancelAction)
                Button(busy ? "Adding…" : "Add map") { Task { await add() } }
                    .keyboardShortcut(.defaultAction)
                    .disabled(picture == nil || busy)
            }
        }
        .formStyle(.grouped)
        .frame(width: 480)
    }

    private func add() async {
        guard let p = picture else { return }
        busy = true
        defer { busy = false }
        struct R: Decodable { let map: String }
        var body: [String: JSONValue] = ["picture": .string(p), "planet": .string(planet), "system": .string(system),
                                         "lon_increasing": .string(lonIncreasing), "lon_left": .number(lonLeft)]
        if !epoch.isEmpty { body["epoch"] = .string(epoch) }
        do {
            let r: R = try await service.postJSON("api/refmaps/add", body, snake: false)
            done(r.map)
        } catch { self.error = error.localizedDescription }
    }
}

/// Night → Advanced → Save as preset…: the current preset and outputs under a name of your own.
struct SavePresetSheet: View {
    let service: DerotService
    let base: String
    let outputs: String
    var done: (String?) -> Void
    @State private var name = ""
    @State private var description = ""
    @State private var error: String?

    var body: some View {
        Form {
            Text("Saves “\(base)” with the outputs chosen here as a preset of your own; it shows in every preset list and on the command line (derot night --preset <name>).")
                .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            TextField("Name", text: $name, prompt: Text("my-jupiter"))
            TextField("Description", text: $description, prompt: Text("optional"))
            if let e = error { Text(e).foregroundStyle(Theme.err).font(.callout) }
            HStack {
                Spacer()
                Button("Cancel") { done(nil) }.keyboardShortcut(.cancelAction)
                Button("Save") { Task { await save() } }.keyboardShortcut(.defaultAction).disabled(name.isEmpty)
            }
        }
        .formStyle(.grouped)
        .frame(width: 440)
    }

    private func save() async {
        struct R: Decodable { let name: String }
        let outs: [JSONValue] = outputs.split(separator: ",").map { .string(String($0)) }
        do {
            let r: R = try await service.postJSON("api/night/preset/save", [
                "name": .string(name), "title": .string(name), "description": .string(description),
                "base": .string(base), "values": .object(["outputs": .array(outs)])], snake: false)
            done(r.name)
        } catch { self.error = error.localizedDescription }
    }
}
