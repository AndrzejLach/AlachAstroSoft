import SwiftUI

@MainActor @Observable
final class NightStore {
    let service: DerotService
    init(service: DerotService) { self.service = service }
}

struct NightView: View {
    var body: some View {
        ContentUnavailableView("Night", systemImage: "hammer", description: Text("Being ported."))
            .toolbar { ToolbarItem(placement: .principal) { TabPicker() } }
    }
}
