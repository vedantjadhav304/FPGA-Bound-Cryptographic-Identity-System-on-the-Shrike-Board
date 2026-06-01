// ============================================================
//  Black-box declaration for SLG47910V native BRAM0 primitive.
//
//  This tells Yosys: "BRAM0 is a hardware module with these
//  ports — do NOT synthesize it, just pass it through."
//
//  Go Configure's P&R will map this to the physical BRAM block.
// ============================================================

(* blackbox *)
module BRAM0 (
    // Read port
    input         BRAM0_RCLK,
    input         BRAM0_RCLKInv,
    input         BRAM0_nRCLKEN,
    input         BRAM0_nREN,
    input  [8:0]  BRAM0_RADDR,
    output [7:0]  BRAM0_RDATA,

    // Write port
    input         BRAM0_WCLK,
    input         BRAM0_WCLKInv,
    input         BRAM0_nWCLKEN,
    input         BRAM0_nWEN,
    input  [8:0]  BRAM0_WADDR,
    input  [7:0]  BRAM0_WDATA,

    // Configuration
    input  [1:0]  RATIO
);
endmodule
