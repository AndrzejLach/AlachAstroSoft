import AppKit
import Charts
import SwiftUI

/// Planet map of the whole night: projections, resolution, source; the result on the stage.
struct MapSection: View {
    @Environment(DerotateStore.self) private var store
    @Environment(AppModel.self) private var app

    private func projBinding(_ p: String) -> Binding<Bool> {
        Binding(get: { store.mapProj.contains(p) },
                set: { on in if on { store.mapProj.insert(p) } else { store.mapProj.remove(p) } })
    }

    var body: some View {
        @Bindable var store = store
        Section("Map") {
            HStack {
                ForEach(["cyl", "north", "south"], id: \.self) { p in
                    Toggle(DerotateStore.mapNames[p] ?? p, isOn: projBinding(p)).toggleStyle(.checkbox)
                }
            }
            .help("Cylindrical: latitude against longitude, the whole night unrolled. Polar: each pole seen from above, out to the equator.")
            Picker("Resolution", selection: $store.mapRes) {
                Text("0.5° (fast)").tag(0.5)
                Text("0.25°").tag(0.25)
                Text("0.1° (large)").tag(0.1)
            }
            Picker("From", selection: $store.mapSource) {
                Text("Sharpened stacks (_conv)").tag("conv")
                Text("Raw stacks").tag("raw")
            }
            .help("Raw stacks give a map for your own processing; sharpened ones show detail right away")
            Toggle("Grid on the PNG", isOn: $store.mapGrid)
            Toggle("Neutral colour", isOn: $store.mapBalance)
                .help("Balance the map pictures and the globe so the planet's average colour is neutral (stacks are often blue or red). The 16-bit TIFF keeps the stacks' own colour for processing.")
                .onChange(of: store.mapBalance) { if store.mapOnStage == "globe" { Task { await store.showGlobe() } } }
            Button { Task { await store.makeMap() } } label: {
                Label("Make map", systemImage: "globe.americas").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .disabled(store.frames.isEmpty || store.running || store.mapProj.isEmpty)
            .help("Every stack in use, in the system above, into <folder>/maps: 16-bit TIFF + PNG per projection, a coverage strip and a log")
            Button { store.showCombine = true } label: {
                Label("Combine nights…", systemImage: "square.stack.3d.down.right").frame(maxWidth: .infinity)
            }
            .buttonStyle(.glass)
            .disabled(store.running)
            .help("One map from several nights: finds your nights, suggests the shortest run that sees every longitude, builds a session folder of links and maps it")
            if store.uvirRoot != nil {
                Text("Venus UV + IR: makes the UV map, the IR map and the colour map mixed from them.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if store.hasMapKinds {
                Picker("Map of", selection: Binding(get: { store.mapKind }, set: { store.setMapKind($0) })) {
                    Text("Colour").tag("colour"); Text("UV").tag("UV"); Text("IR").tag("IR")
                }
                .pickerStyle(.segmented)
                .help("The colour map (R = IR, G = ½ IR + ½ UV, B = UV, brightness = UV) or one filter's own map")
            }
            if !store.mapPreviews.isEmpty {
                Picker("Show", selection: Binding(get: { store.mapOnStage ?? "" }, set: { store.showMap($0) })) {
                    ForEach(["cyl", "north", "south", "rings", "rings_plan"].filter { store.mapPreviews[$0] != nil } + (store.mapTif != nil ? ["globe"] : []), id: \.self) {
                        Text(DerotateStore.mapNames[$0] ?? $0).tag($0)
                    }
                }
                .pickerStyle(.segmented)
                if let c = store.mapCoverage, let img = NSImage(contentsOfFile: c) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Longitudes each stack added").font(.caption).foregroundStyle(.secondary)
                        Image(nsImage: img).resizable().interpolation(.none).frame(height: 60)
                            .clipShape(.rect(cornerRadius: 4))
                    }
                }
                Button { store.processMap(app: app) } label: {
                    Label("Process map…", systemImage: "slider.horizontal.3").frame(maxWidth: .infinity)
                }
                .help("Open the map in the Process tab: sharpening, colour and levels on the seen part, across longitude 0/360 without a seam. Saving remakes the polar views; the globe then uses it.")
                if store.mapRingsTif != nil {
                    Button { store.processRings(app: app) } label: {
                        Label("Process rings…", systemImage: "circle.circle").frame(maxWidth: .infinity)
                    }
                    .help("Open Saturn's ring map in the Process tab: sharpening, colour and levels around the rings without a seam. Saving remakes the ring map pictures; the globe's rings then use it (at the original rings' brightness).")
                }
                if store.mapHasProcessed {
                    Toggle("Processed map", isOn: $store.mapUseProcessed)
                        .help("Show the newest map and ring map saved in the Process tab (their own colour and levels) on the stage, the globe and its animations. Off: as made.")
                        .onChange(of: store.mapUseProcessed) { Task { await store.refreshMapVersion() } }
                }
                Button { Task { await store.copySessions() } } label: {
                    Label("Copy sessions table", systemImage: "tablecells").frame(maxWidth: .infinity)
                }
                .help("The nights in this map (date, stacks, UT, longitudes, photo links from Settings → Site) on the clipboard as a table: paste it into a forum post or a document. Also saved beside the map.")
                Button("Reveal in Finder", systemImage: "folder") { store.revealMap() }
            }
            Text(store.mapStatus).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
        }
        // a map processed in the Process tab meanwhile (only then: the tab is kept between switches)
        .task(id: app.process.savedGen) { await store.refreshMapVersion(processGen: app.process.savedGen) }
        .sheet(isPresented: $store.showCombine) { CombineSheet().environment(store) }
        if store.mapTif != nil { GlobeSection() }
    }
}
