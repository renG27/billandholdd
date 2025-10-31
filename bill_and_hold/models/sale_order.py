# -*- coding: utf-8 -*-
import logging
from odoo import models, api # Tambahkan api jika belum ada

_logger = logging.getLogger(__name__)

class SaleOrder(models.Model):
    _inherit = 'sale.order'

    # Gunakan api.model_create_multi agar decorator sesuai
    @api.model_create_multi
    def _create_invoices(self, grouped=False, final=False, date=None):
        # Panggil super() dulu, JANGAN pakai sudo di sini
        invoices = super(SaleOrder, self)._create_invoices(grouped=grouped, final=final, date=date)

        _logger.info("--- Starting Bill and Hold process for SOs: %s ---", self.mapped('name'))
        
        # Lokasi target (misal: Docking Area BH)
        try:
            # Tidak perlu sudo untuk env.ref
            location_target = self.env.ref('bill_and_hold.location_docking_bh')
        except ValueError:
            _logger.error("Lokasi 'bill_and_hold.location_docking_bh' tidak ditemukan!")
            return invoices # Hentikan jika lokasi tidak ada

        # Tidak perlu sudo untuk search
        internal_picking_type = self.env['stock.picking.type'].search([
            ('code', '=', 'internal'),
            ('warehouse_id.company_id', 'in', [self.env.company.id, False])
        ], limit=1)

        if not internal_picking_type:
             _logger.warning("Tipe Operasi Internal Transfer tidak ditemukan!")
             # Pertimbangkan raise UserError jika ini wajib

        # Definisikan model dengan sudo untuk operasi stok
        StockPicking = self.env['stock.picking'].sudo()
        StockMove = self.env['stock.move'].sudo()

        for so in self: # Iterasi self (recordset sale.order) - env user asli
            # Filter picking asli (tidak perlu sudo)
            pickings_to_process = so.picking_ids.filtered(
                lambda p: p.picking_type_code == 'outgoing' and p.state not in ('done', 'cancel')
            )
            _logger.info("Found %d pickings to process for SO %s.", len(pickings_to_process), so.name)

            for picking in pickings_to_process:
                
                _logger.info("Unreserving original picking %s (if reserved).", picking.name)
                # Gunakan sudo() pada picking asli saat unreserve
                picking.sudo().do_unreserve() 
                
                # Buat IT dengan sudo() dari StockPicking
                internal_transfer = StockPicking.create({
                    'picking_type_id': internal_picking_type.id,
                    'location_id': picking.location_id.id, # Baca dari picking asli (tidak perlu sudo)
                    'location_dest_id': location_target.id,
                    'origin': f"{picking.origin} - Billed", 
                    'bill_and_hold_do_id': picking.id 
                })
                
                # Tulis link ke picking asli dengan sudo()
                picking.sudo().write({'bill_and_hold_it_id': internal_transfer.id})
                
                _logger.info("Created internal transfer %s for picking %s.", internal_transfer.name, picking.name)

                move_vals_list = []
                # Baca moves asli (tidak perlu sudo)
                for move_line in picking.move_ids:
                    move_vals_list.append({
                        'name': move_line.product_id.name,
                        'product_id': move_line.product_id.id,
                        'product_uom_qty': move_line.product_uom_qty,
                        'product_uom': move_line.product_uom.id,
                        'picking_id': internal_transfer.id, # ID dari IT yg baru dibuat (pakai sudo)
                        'location_id': move_line.location_id.id, # Baca dari move asli
                        'location_dest_id': location_target.id,
                    })
                
                # Buat moves baru dengan sudo() dari StockMove
                new_moves = StockMove.create(move_vals_list)
                _logger.info("Created %d stock moves for internal transfer.", len(new_moves))
                
                # Jalankan aksi pada IT dengan sudo()
                # Kita panggil aksi pada recordset IT yang didapat dari create (sudah sudo)
                internal_transfer.action_confirm() 
                # Cek state setelah confirm (tidak perlu sudo)
                if internal_transfer.state != 'assigned':
                     # Jalankan assign dengan sudo()
                     internal_transfer.action_assign() 
                _logger.info("Confirmed/Assigned internal transfer %s. State is now: %s.", internal_transfer.name, internal_transfer.state)

                _logger.info("Updating original picking %s source location to target.", picking.name)
                 # Ubah moves asli dengan sudo()
                picking.move_ids.sudo().write({'location_id': location_target.id})
                
                # Jalankan assign pada picking asli dengan sudo()
                picking.sudo().action_assign()
                _logger.info("Re-assigned original picking %s. State is now: %s.", picking.name, picking.state)

                _logger.info("Setting owner on original picking's moves...")
                 # Ubah moves asli dengan sudo()
                picking.move_ids.sudo().write({'restrict_partner_id': so.partner_id.id})


        _logger.info("--- Finished Bill and Hold process ---")
        return invoices