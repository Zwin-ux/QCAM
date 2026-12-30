// Packed display projects for QCAM. No part generation or machining operations.
import CryptoKit
import Darwin
import Foundation
import Metal

enum RenderError: Error { case device, input, format, buffer, pipeline, drawing }

// Check the same private snapshot that will be uploaded to Metal. A file
// with a valid mesh header can still describe a different revision.
func checkedMesh(_ path: String, expected: String) throws -> Data {
    let fd = Darwin.open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK)
    guard fd >= 0 else { throw RenderError.input }
    let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
    defer { try? handle.close() }
    var info = stat()
    guard fstat(fd, &info) == 0, info.st_mode & mode_t(S_IFMT) == mode_t(S_IFREG),
          info.st_size >= 16, info.st_size <= 56 * 1024 * 1024 else { throw RenderError.input }
    let size = Int(info.st_size)
    guard let bytes = try handle.read(upToCount: size + 1), bytes.count == size,
          bytes.prefix(4) == Data("QCM1".utf8) else { throw RenderError.format }
    let actual = SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
    guard actual == expected else { throw RenderError.input }
    return bytes
}

struct Assets {
    let vertices: MTLBuffer
    let parts: MTLBuffer
    var count: Int
    let groups: Int
    var objects: Int
    let streaming: Bool

    mutating func append(_ line: String) throws {
        guard streaming, objects < 512, line.utf8.count < 18*1024*1024,
              let data = Data(base64Encoded: String(line.dropFirst())),
              data.count >= 128, (data.count-32)%96 == 0,
              count*32+data.count-32<=vertices.length else { throw RenderError.format }
        data.withUnsafeBytes { raw in
            let ptr=raw.baseAddress!
            parts.contents().advanced(by:objects*32).copyMemory(from:ptr,byteCount:32)
            vertices.contents().advanced(by:count*32).copyMemory(from:ptr.advanced(by:32),byteCount:data.count-32)
        }
        count+=(data.count-32)/32
        objects+=1
    }

    init(_ gpu: MTLDevice, _ file: String, _ expected: String?) throws {
        streaming = file=="--build"
        if streaming {
            guard let info = gpu.makeBuffer(length:512*32,options:.storageModeShared),
                  let mesh = gpu.makeBuffer(length:56*1024*1024,options:.storageModeShared)
                else {throw RenderError.buffer}
            count=0
            groups=18
            objects=0
            parts=info
            vertices=mesh
            return
        }
        guard let expected = expected else { throw RenderError.input }
        let bytes = try checkedMesh(file, expected: expected)
        let size = bytes.count
        let header = bytes.withUnsafeBytes { Array($0.bindMemory(to: UInt32.self).prefix(4)) }
        let n = Int(header[1]), length = Int(header[2]), layers = Int(header[3])
        guard (1...512).contains(n), (1...18).contains(layers),
              length >= 3, length % 3 == 0, 16+32*(n+length)==size else { throw RenderError.format }
        (parts, vertices) = try bytes.withUnsafeBytes { src -> (MTLBuffer,MTLBuffer) in
            let ptr = src.baseAddress!.advanced(by: 16)
            guard let info=gpu.makeBuffer(bytes:ptr,length:32*n,options:.storageModeShared),
                  let mesh=gpu.makeBuffer(bytes:ptr.advanced(by: 32*n),length:32*length,options:.storageModeShared)
                else { throw RenderError.buffer }
            return (info,mesh)
        }
        count = length
        groups = layers
        objects = n
    }
}

func texture(_ gpu: MTLDevice, _ kind: MTLPixelFormat, _ w: Int, _ h: Int) throws -> MTLTexture {
    let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat:kind,width:w,height:h,mipmapped:false)
    d.storageMode = .private
    d.usage = [.renderTarget,.shaderRead]
    guard let t=gpu.makeTexture(descriptor:d) else {throw RenderError.buffer}
    return t
}

struct Frame {
    let normals: MTLTexture
    let distance: MTLTexture
    let pixels: MTLBuffer
    init(_ gpu: MTLDevice, _ w: Int, _ h: Int) throws {
        normals = try texture(gpu,.rgba16Float,w,h)
        distance = try texture(gpu,.depth32Float,w,h)
        guard let buf=gpu.makeBuffer(length:w*h*4,options:.storageModeShared) else {throw RenderError.buffer}
        pixels = buf
    }
}

final class AssemblyRenderer {
    let gpu: MTLDevice
    let queue: MTLCommandQueue
    let shade: MTLComputePipelineState
    let surface,shadow: MTLRenderPipelineState
    let compare: MTLDepthStencilState
    var assets: Assets
    let shadowMap: MTLTexture
    var frame: Frame

    init(source: String, model: String, expected: String?) throws {
        guard let device=MTLCreateSystemDefaultDevice(), let commands=device.makeCommandQueue() else {
            throw RenderError.device
        }
        gpu=device
        queue=commands
        assets = try Assets(device,model,expected)
        frame = try Frame(device,2,2)
        shadowMap = try texture(device,.depth32Float,1536,1536)
        let shader = try device.makeLibrary(source:source,options:nil)
        guard let fun=shader.makeFunction(name:"illuminate") else {throw RenderError.pipeline}
        shade = try device.makeComputePipelineState(function:fun)
        func geometry(_ vertex:String,_ fragment:String?) throws -> MTLRenderPipelineState {
            let d=MTLRenderPipelineDescriptor()
            d.vertexFunction=shader.makeFunction(name:vertex)
            if let f=fragment {
                d.fragmentFunction=shader.makeFunction(name:f)
                d.colorAttachments[0].pixelFormat = .rgba16Float
            }
            d.depthAttachmentPixelFormat = .depth32Float
            return try device.makeRenderPipelineState(descriptor:d)
        }
        surface = try geometry("modelVertex","modelSurface")
        shadow = try geometry("shadowVertex",nil)
        let rule = MTLDepthStencilDescriptor()
        rule.isDepthWriteEnabled = true
        rule.depthCompareFunction = .less
        guard let compareState=device.makeDepthStencilState(descriptor:rule) else {throw RenderError.pipeline}
        compare = compareState
    }

    func draw(_ args:[Float]) throws {
        guard args.count==24, args.allSatisfy({$0.isFinite && abs($0)<100000}),
              args[0]>=1,args[1]>=1,args[0]<=3072,args[1]<=3072,
              args[0]*args[1]<=5500000, args[2]>0.01, args[3]>=0,args[3]<=1,args[7]>0.01,
              args[0].rounded()==args[0],args[1].rounded()==args[1] else {throw RenderError.input}
        let w=Int(args[0]),h=Int(args[1])
        var lens=args
        lens[23]=Float(assets.objects)
        if frame.normals.width != w || frame.normals.height != h {
            frame=try Frame(gpu,w,h)
        }
        guard let batch=queue.makeCommandBuffer() else {throw RenderError.drawing}
        for cast in [true,false] {
            let pass=MTLRenderPassDescriptor()
            let depth=pass.depthAttachment!
            depth.texture = cast ? shadowMap : frame.distance
            depth.loadAction = .clear
            depth.storeAction = .store
            depth.clearDepth = 1
            if !cast {
                let info=pass.colorAttachments[0]!
                info.texture=frame.normals
                info.loadAction = .clear
                info.storeAction = .store
                info.clearColor=MTLClearColorMake(0,0,0,0)
            }
            guard let e=batch.makeRenderCommandEncoder(descriptor:pass) else {throw RenderError.drawing}
            e.setRenderPipelineState(cast ? shadow : surface)
            e.setDepthStencilState(compare)
            e.setCullMode(.none)
            e.setVertexBuffer(assets.vertices,offset:0,index:0)
            e.setVertexBuffer(assets.parts,offset:0,index:1)
            lens.withUnsafeBytes { e.setVertexBytes($0.baseAddress!,length:$0.count,index:2) }
            if assets.count>0 {
                e.drawPrimitives(type:.triangle,vertexStart:0,vertexCount:assets.count)
            }
            e.endEncoding()
        }
        guard let e=batch.makeComputeCommandEncoder() else {throw RenderError.drawing}
        e.setComputePipelineState(shade)
        e.setTexture(frame.normals,index:0)
        e.setTexture(frame.distance,index:1)
        e.setTexture(shadowMap,index:2)
        e.setBuffer(frame.pixels,offset:0,index:0)
        e.setBuffer(assets.parts,offset:0,index:1)
        lens.withUnsafeBytes { e.setBytes($0.baseAddress!,length:$0.count,index:2) }
        let x=shade.threadExecutionWidth,y=min(8,shade.maxTotalThreadsPerThreadgroup/x)
        e.dispatchThreads(MTLSize(width:w,height:h,depth:1),threadsPerThreadgroup:MTLSize(width:x,height:y,depth:1))
        e.endEncoding()
        batch.commit()
        batch.waitUntilCompleted()
        if let error=batch.error {throw error}
        let output=Data(bytesNoCopy:frame.pixels.contents(),count:w*h*4,deallocator:.none)
        try FileHandle.standardOutput.write(contentsOf:output)
    }
}

func run() throws {
    let args = CommandLine.arguments
    guard args.count >= 3 else { throw RenderError.input }
    let streaming = args[2] == "--build"
    guard args.count == (streaming ? 3 : 4) else { throw RenderError.input }
    let shader = try String(contentsOfFile:args[1],encoding:.utf8)
    let engine = try AssemblyRenderer(source:shader, model:args[2], expected: streaming ? nil : args[3])
    let decoder=JSONDecoder()
    while let line=readLine() {
        try autoreleasepool {
            if line.hasPrefix("+") {
                try engine.assets.append(line)
                return
            }
            guard line.utf8.count<=2048 else {throw RenderError.input}
            let lens=try decoder.decode([Float].self,from:Data(line.utf8))
            try engine.draw(lens)
        }
    }
}
do {try run()} catch {
    FileHandle.standardError.write(Data(String(describing:error).utf8))
    exit(1)
}
