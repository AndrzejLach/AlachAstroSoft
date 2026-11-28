import SwiftUI

@MainActor @Observable
final class DerotateStore {
    let service: DerotService
    init(service: DerotService) { self.service = service }
}

struct DerotateView: View {
    var body: some View {
        ContentUnavailableView("Derotate", systemImage: "hammer", description: Text("Being ported."))
            .toolbar { ToolbarItem(placement: .principal) { TabPicker() } }
    }
}
