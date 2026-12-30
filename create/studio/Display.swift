// Interactive orthographic Metal viewport. Binary image replies on stdout only.
import Foundation
import Metal
enum PictureError: Error { case device, metal, frame, write, inputs, contract }

final class Engine {
    let gpu: MTLDevice
    let queue: MTLCommandQueue
    let pipe: MTLComputePipelineState
    var surface: MTLBuffer
    var width: Int
    var height: Int

    init(width: Int, height: Int, source: String) throws {
        self.width=width
        self.height=height
        guard let device=MTLCreateSystemDefaultDevice(),let queue=device.makeCommandQueue() else {
            throw PictureError.device
        }
        gpu=device
        self.queue=queue
        let library=try device.makeLibrary(source:source,options:nil)
        guard let function=library.makeFunction(name:"studio"),
              let buffer=device.makeBuffer(length:width*height*4,options:.storageModeShared)
        else { throw PictureError.metal }
        surface=buffer
        pipe=try device.makeComputePipelineState(function:function)
    }
    func pass(_ lens:[Float]) throws {
        guard lens.count==40,lens.allSatisfy({$0.isFinite}),
              lens[0]>=1,lens[1]>=1,lens[0]<=4096,lens[1]<=4096,
              lens[2]>=1,lens[2]<=16,
              lens[7]>0 else {throw PictureError.inputs}
        width=Int(lens[0])
        height=Int(lens[1])
        if surface.length<width*height*4 {
            guard let grown=gpu.makeBuffer(length:width*height*4,options:.storageModeShared)
                else {throw PictureError.frame}
            surface=grown
        }
        guard
              let batch=queue.makeCommandBuffer(),
              let enc=batch.makeComputeCommandEncoder() else { throw PictureError.frame }
        enc.setComputePipelineState(pipe)
        enc.setBuffer(surface,offset:0,index:0)
        lens.withUnsafeBytes { input in enc.setBytes(input.baseAddress!,length:input.count,index:1) }
        let widthGroup=pipe.threadExecutionWidth
        let heightGroup=min(8,pipe.maxTotalThreadsPerThreadgroup/widthGroup)
        enc.dispatchThreads(MTLSize(width:width,height:height,depth:1),
                            threadsPerThreadgroup:MTLSize(width:widthGroup,height:heightGroup,depth:1))
        enc.endEncoding()
        batch.commit()
        batch.waitUntilCompleted()
        if let error=batch.error { throw error }
    }

    func emit() throws {
        let pixelData=Data(bytesNoCopy:surface.contents(),count:width*height*4,deallocator:.none)
        try FileHandle.standardOutput.write(contentsOf:pixelData)
    }
}

func run() throws {
    guard CommandLine.arguments.count==2 else {throw PictureError.inputs}
    let source=try String(contentsOfFile:CommandLine.arguments[1],encoding:.utf8)
    let engine=try Engine(width:1,height:1,source:source)
    let decoder=JSONDecoder()
    while let line=readLine() {
        try autoreleasepool {
            guard line.utf8.count<=4096 else {throw PictureError.inputs}
            let lens=try decoder.decode([Float].self,from:Data(line.utf8))
            try engine.pass(lens)
            try engine.emit()
        }
    }
}
do {try run()} catch {
    FileHandle.standardError.write(Data(String(describing:error).utf8))
    exit(1)
}
