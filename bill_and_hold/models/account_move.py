# -*- coding: utf-8 -*-
import logging
from odoo import models, api # Tambahkan api

_logger = logging.getLogger(__name__)

class AccountMove(models.Model):
    _inherit = 'account.move'

    # Gunakan api.model agar method bisa dipanggil meskipun self kosong
    @api.model
    def _reverse_billed_stock_move(self):
        _logger.info("--- Starting Bill and Hold REVERSAL process for invoices: %s ---", self.mapped('name'))
        
        # Lokasi target (misal: Docking Area BH) & Lokasi Stok
        try:
            # Tidak perlu sudo untuk env.ref
            location_docking_bh = self.env.ref('bill_and_hold.location_docking_bh')
            location_stock = self.env.ref('stock.stock_location_stock')
        except ValueError as e:
            _logger.error("Lokasi Bill and Hold atau Lokasi Stock tidak ditemukan: %s", e)
            return # Hentikan jika lokasi tidak ada

        # Tidak perlu sudo untuk search
        internal_picking_type = self.env['stock.picking.type'].search([
            ('code', '=', 'internal'),
            ('warehouse_id.company_id', 'in', [self.env.company.id, False])
        ], limit=1)
        
        if not internal_picking_type:
             _logger.warning("Tipe Operasi Internal Transfer tidak ditemukan untuk reversal!")
             # Pertimbangkan raise UserError

        # Definisikan model dengan sudo untuk operasi stok
        StockPicking = self.env['stock.picking'].sudo()
        StockMove = self.env['stock.move'].sudo()
        StockMoveLine = self.env['stock.move.line'].sudo()

        # Iterasi account.move (self) - env user asli
        for move in self.filtered(lambda m: m.move_type == 'out_invoice'):
            # Baca SO (tidak perlu sudo)
            sale_orders = move.invoice_line_ids.sale_line_ids.order_id

            for so in sale_orders:
                # Cari DO asli yang perlu direset (tidak perlu sudo)
                # Filter berdasarkan lokasi sumber saat ini
                pickings_to_reset = so.picking_ids.filtered(
                    lambda p: p.location_id == location_docking_bh and p.state not in ('done', 'cancel')
                )
                _logger.info("Found %d pickings to reset location for SO %s.", len(pickings_to_reset), so.name)

                # Cari kuantitas yang benar-benar ada di lokasi target untuk di-reverse
                # Kita perlu mencari IT asli yang sudah 'done'
                related_it_done = self.env['stock.picking'].search([
                    ('origin', '=', f"{so.name} - Billed"), # Asumsi origin IT
                    ('state', '=', 'done'),
                    ('location_dest_id', '=', location_docking_bh.id)
                ])
                # Buat dictionary: product_id -> qty_done di lokasi target
                qty_in_target_map = {}
                for it in related_it_done:
                    for m in it.move_ids:
                        current_qty = qty_in_target_map.get(m.product_id.id, 0)
                        qty_in_target_map[m.product_id.id] = current_qty + sum(m.move_line_ids.mapped('qty_done'))

                if not pickings_to_reset and not qty_in_target_map:
                    _logger.info("No pickings to reset or quantity in target location found for SO %s.", so.name)
                    continue

                # Buat SATU transfer reversal per SO (jika ada qty di target)
                reverse_transfer = False
                moves_to_create = []

                if qty_in_target_map:
                    # Buat header transfer reversal dengan sudo
                    reverse_transfer = StockPicking.create({
                        'picking_type_id': internal_picking_type.id,
                        'location_id': location_docking_bh.id,
                        'location_dest_id': location_stock.id,
                        # Gunakan origin SO + Reversal agar lebih jelas
                        'origin': f"Reversal B&H for {so.name}", 
                        'move_type': 'direct',
                    })
                    _logger.info("Created reverse transfer %s for SO %s.", reverse_transfer.name, so.name)

                    # Siapkan vals untuk stock.move
                    # Ambil data produk dari SO lines agar lebih akurat
                    for so_line in so.order_line.filtered(lambda l: l.product_id.id in qty_in_target_map and qty_in_target_map[l.product_id.id] > 0):
                        qty_to_reverse = qty_in_target_map[so_line.product_id.id]
                        moves_to_create.append({
                            'name': f"Reversal of {so_line.product_id.name}",
                            'product_id': so_line.product_id.id,
                            'product_uom_qty': qty_to_reverse,
                            'product_uom': so_line.product_uom.id,
                            'picking_id': reverse_transfer.id,
                            'location_id': location_docking_bh.id,
                            'location_dest_id': location_stock.id,
                            # Jika perlu link ke SO line: 'sale_line_id': so_line.id 
                        })

                if moves_to_create:
                    # Buat moves reversal dengan sudo
                    new_moves = StockMove.create(moves_to_create) 
                    _logger.info("Created %d stock moves for reverse transfer %s.", len(new_moves), reverse_transfer.name)
                    
                    # Jalankan aksi & validasi pada reversal dengan sudo
                    reverse_transfer.action_confirm()
                    reverse_transfer.action_assign()
                    
                    _logger.info("Setting 'quantity_done' on reverse moves...")
                    # Set qty_done di moves dengan sudo
                    for rev_move in reverse_transfer.move_ids:
                        rev_move.quantity_done = rev_move.product_uom_qty
                    
                    _logger.info("Validating reverse transfer %s...", reverse_transfer.name)
                    # Panggil _action_done dengan sudo (lebih aman)
                    reverse_transfer._action_done() 
                    
                    # Kita tidak bisa clear owner di sini karena move_line baru dibuat
                    # _logger.info("Clearing owner on reverse move lines...")
                    # for rev_move in reverse_transfer.move_ids:
                    #     for line in rev_move.move_line_ids.sudo(): # Perlu sudo untuk baca/tulis line
                    #         line.owner_id = False 
                else:
                     _logger.warning("No moves created for reversal SO %s, possibly quantity map was empty.", so.name)


                # Reset lokasi DO asli (jika ada) dengan sudo
                for picking in pickings_to_reset:
                    _logger.info("Resetting original picking %s source location.", picking.name)
                    # Gunakan sudo untuk write ke moves DO asli
                    picking.move_ids.sudo().write({'location_id': location_stock.id}) 

        _logger.info("--- Finished Bill and Hold REVERSAL process ---")


    def button_cancel(self):
        # Jalankan reversal (sudah handle sudo di dalamnya) - tidak perlu sudo di sini
        self._reverse_billed_stock_move()
        # Panggil super() (tidak perlu sudo)
        return super(AccountMove, self).button_cancel()

    def unlink(self):
        # Jalankan reversal (sudah handle sudo di dalamnya) - tidak perlu sudo di sini
        self._reverse_billed_stock_move()
        # Panggil super() (tidak perlu sudo)
        return super(AccountMove, self).unlink()